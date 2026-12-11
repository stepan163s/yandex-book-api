"""Inventory network contracts in an Android APK without decompiling it."""
import argparse
import hashlib
import json
import re
import struct
import zipfile
from collections import defaultdict
from pathlib import Path

CACHE_VERSION = 1
ROUTE = re.compile(rb'(?<![\w/])/?(?:api/v\d+|a/\d+|node-api)/[a-zA-Z0-9_{}./-]+')
OPERATION = re.compile(r'^(query|mutation|subscription)\s+([A-Za-z_]\w*)\s*(?=[({])')
HTTP = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS', 'HTTP'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Dex:
    def __init__(self, data):
        self.data = data
        self.strings = [self.string(offset) for offset, in self.table(56, '<I')]
        self.types = [self.strings[index] for index, in self.table(64, '<I')]
        self.methods = list(self.table(88, '<HHI'))

    def table(self, header, fmt):
        count, start = struct.unpack_from('<II', self.data, header)
        size = count * struct.calcsize(fmt)
        return struct.iter_unpack(fmt, self.data[start:start + size])

    def uleb(self, offset):
        value = shift = 0
        while True:
            byte = self.data[offset]
            offset += 1
            value |= (byte & 127) << shift
            if byte < 128:
                return value, offset
            shift += 7

    def string(self, offset):
        _, start = self.uleb(offset)
        return self.data[start:self.data.index(0, start)].decode('utf-8', errors='replace')

    def encoded_value(self, offset):
        header = self.data[offset]
        offset += 1
        kind, arg = header & 31, header >> 5
        if kind == 0x1c:
            count, offset = self.uleb(offset)
            items = []
            for _ in range(count):
                value, offset = self.encoded_value(offset)
                items.append(value)
            return items, offset
        if kind == 0x1d:
            value, offset = self.annotation(offset)
            return value, offset
        if kind == 0x1e:
            return None, offset
        if kind == 0x1f:
            return bool(arg), offset
        end = offset + arg + 1
        number = int.from_bytes(self.data[offset:end], 'little')
        if kind == 0x17:
            return self.strings[number], end
        return number, end

    def annotation(self, offset):
        index, offset = self.uleb(offset)
        count, offset = self.uleb(offset)
        values = {}
        for _ in range(count):
            key, offset = self.uleb(offset)
            values[self.strings[key]], offset = self.encoded_value(offset)
        return {'type': self.types[index], 'values': values}, offset

    def annotation_set(self, offset):
        if not offset:
            return []
        count, = struct.unpack_from('<I', self.data, offset)
        return [self.annotation(start + 1)[0] for start, in
                struct.iter_unpack('<I', self.data[offset + 4:offset + 4 + 4 * count])]

    def annotated_http(self):
        for class_def in self.table(96, '<8I'):
            directory = class_def[5]
            if not directory:
                continue
            _, fields, methods, parameters = struct.unpack_from('<4I', self.data, directory)
            start = directory + 16 + 8 * fields
            parameter_sets = dict(struct.iter_unpack(
                '<II', self.data[start + 8 * methods:start + 8 * (methods + parameters)]))
            for method_id, offset in struct.iter_unpack('<II', self.data[start:start + 8 * methods]):
                annotations = self.annotation_set(offset)
                verbs = []
                for item in annotations:
                    name = item['type'].rsplit('/', 1)[-1].rstrip(';')
                    if name in HTTP:
                        verbs.append((name, item['values']))
                if not verbs:
                    continue
                args = []
                if method_id in parameter_sets:
                    position = parameter_sets[method_id]
                    count, = struct.unpack_from('<I', self.data, position)
                    args = [self.annotation_set(ref) for ref, in struct.iter_unpack(
                        '<I', self.data[position + 4:position + 4 + 4 * count])]
                owner, _, name = self.methods[method_id]
                for verb, values in verbs:
                    yield {'verb': values.get('method', verb),
                           'path': values.get('path', values.get('value', '')),
                           'owner': self.types[owner], 'method': self.strings[name],
                           'parameters': args, 'annotations': annotations}


def inspect_member(name, data):
    result = {'routes': sorted({x.group().decode().lstrip('/') for x in ROUTE.finditer(data)}),
              'graphql': [], 'http': []}
    if name.endswith('.dex'):
        dex = Dex(data)
        for value in dex.strings:
            match = OPERATION.match(value)
            if match:
                result['graphql'].append({'kind': match[1], 'name': match[2],
                                          'sha256': digest(value.encode()), 'document': value,
                                          'has_selection': '{' in value and '}' in value})
        result['http'] = list(dex.annotated_http())
        result['string_count'] = len(dex.strings)
    return result


def selected(name):
    return name.endswith(('.dex', '.so')) or name.startswith(('assets/', 'res/raw/', 'res/xml/'))


def scan(apks, cache):
    inventory = {'archives': [], 'members': {}, 'routes': {}, 'graphql': [], 'http': []}
    route_sources = defaultdict(list)
    hits = misses = 0
    for apk in apks:
        with zipfile.ZipFile(apk) as archive:
            inventory['archives'].append({'name': apk.name, 'entries': len(archive.infolist()),
                                          'sha256': digest(apk.read_bytes())})
            for member in archive.infolist():
                if member.is_dir() or not selected(member.filename):
                    continue
                name = f'{apk.name}:{member.filename}'
                data = archive.read(member)
                hash_value = digest(data)
                cached = cache / f'{CACHE_VERSION}-{hash_value}.json'
                if cached.exists():
                    item = json.loads(cached.read_text())
                    hits += 1
                else:
                    item = inspect_member(member.filename, data)
                    cached.write_text(json.dumps(item, ensure_ascii=True))
                    misses += 1
                inventory['members'][name] = {'sha256': hash_value, 'size': len(data),
                                              'string_count': item.get('string_count')}
                for route in item['routes']:
                    route_sources[route].append(name)
                inventory['graphql'].extend(dict(entry, source=name) for entry in item['graphql'])
                inventory['http'].extend(dict(entry, source=name) for entry in item['http'])
    inventory['routes'] = dict(sorted(route_sources.items()))
    return inventory, hits, misses


def difference(old, new):
    def changes(before, after):
        return {'added': sorted(after.keys() - before.keys()),
                'removed': sorted(before.keys() - after.keys()),
                'changed': sorted(key for key in before.keys() & after.keys()
                                  if before[key] != after[key])}

    def operations(snapshot):
        grouped = defaultdict(set)
        for item in snapshot['graphql']:
            grouped[f"{item['kind']} {item['name']}"].add(item['sha256'])
        return grouped

    def endpoints(snapshot):
        grouped = defaultdict(set)
        for item in snapshot['http']:
            key = f"{item['verb']} {item['path']}"
            grouped[key].add(json.dumps({
                'parameters': item['parameters'],
                'annotations': item['annotations'],
            }, sort_keys=True))
        return grouped

    return {'members': changes(old['members'], new['members']),
            'routes': changes(dict.fromkeys(old['routes']), dict.fromkeys(new['routes'])),
            'graphql': changes(operations(old), operations(new)),
            'http': changes(endpoints(old), endpoints(new))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('apk', type=Path, help='APK or directory containing base and split APKs')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--cache', type=Path, default=Path.home() / '.cache' / 'yandex-book-apk-audit')
    args = parser.parse_args()
    apks = sorted(args.apk.glob('*.apk')) if args.apk.is_dir() else [args.apk]
    if not apks:
        parser.error('No APK files found')
    args.cache.mkdir(parents=True, exist_ok=True)
    inventory, hits, misses = scan(apks, args.cache)
    if args.baseline:
        inventory['diff'] = difference(json.loads(args.baseline.read_text()), inventory)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(inventory, ensure_ascii=True, indent=2) + '\n')
    print(f"{len(apks)} APKs, {len(inventory['members'])} scanned entries, "
          f"{len(inventory['routes'])} path strings, {len(inventory['http'])} HTTP annotations, "
          f"{len(inventory['graphql'])} GraphQL entries. Cache hits: {hits}, parsed: {misses}.")


if __name__ == '__main__':
    main()
