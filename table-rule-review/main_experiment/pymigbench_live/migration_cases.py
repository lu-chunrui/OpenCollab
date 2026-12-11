"""Executable small-workspace replays of public PyMigBench API mappings."""

from dataclasses import dataclass


PATH = "unipath__pathlib__studentenportal@web__4842cff0"
CAPIRCA = "ipaddr__ipaddress__google@capirca__eb768ea7"
FAUCET = "ipaddr__ipaddress__reannz@faucet__4a23ef8e"
RTAPI = "ipaddr__ipaddress__rvojcik@rtapi__2c25c053"
AIORTC = "attrs__dataclasses__aiortc@aiortc__270edaf4"
AIOHTTP = "attrs__dataclasses__keepsafe@aiohttp__e51fb1ff"
ALICE = "attrs__dataclasses__project-alice-assistant@projectalice__f1fe8cb8"
CFPB = "unicodecsv__csv__cfpb@cfgov-refresh__b4beec37"
SEED = "unicodecsv__csv__seed-platform@seed__119ba4b7"


@dataclass(frozen=True)
class Case:
    source: str
    goal: str
    old_a: str
    new_a: str
    old_c: str
    reference_c: str
    old_api: str
    new_api: str
    tests: tuple
    affected: bool = True

    @property
    def renames(self):
        return [(self.old_api, self.new_api)] if self.old_api != self.new_api else []


def consumer(api, params, expression):
    return f"from a import {api}\n\n\ndef produce_c({params}):\n    return {expression}\n"


def make(source, goal, params, old_api, old_a, old_call, new_api, new_a, new_call, tests):
    return Case(source, goal, old_a, new_a, consumer(old_api, params, old_call),
                consumer(new_api, params, new_call), old_api, new_api, tuple(tests))


IP = "import ipaddress\n\n\n"
CSV = "import csv\nimport io\n\n\n"
CASES = {
    "path-ancestor": make(PATH, "produce_c(path, levels) 返回向上 levels 层的 POSIX 路径，levels 从 1 开始。", "path, levels",
        "ancestor", "from pathlib import PurePosixPath\n\n\ndef ancestor(path, levels):\n    return str(PurePosixPath(path).parents[levels - 1])\n",
        "ancestor(path, levels)", "parents", "from pathlib import PurePosixPath\n\n\ndef parents(path):\n    return tuple(str(p) for p in PurePosixPath(path).parents)\n",
        "parents(path)[levels - 1]", [(("/app/src/main.py", 1), "/app/src"), (("/x/y/z.txt", 2), "/x"),
                                     (("repo/src/a.py", 2), "repo"), (("/x/file", 2), "/")]),
    "ip-network-mask": make(CAPIRCA, "produce_c(text) 返回标准网络前缀文本，要接受地址中带有主机位。", "text",
        "IPNetwork", IP + "def IPNetwork(text):\n    return str(ipaddress.ip_network(text, strict=False))\n", "IPNetwork(text)",
        "ip_network", IP + "def ip_network(text, *, strict=True):\n    return str(ipaddress.ip_network(text, strict=strict))\n", "ip_network(text, strict=False)",
        [(("192.0.2.79/24",), "192.0.2.0/24"), (("198.51.100.57/27",), "198.51.100.32/27"),
         (("2001:db8::7/64",), "2001:db8::/64"), (("203.0.113.4/32",), "203.0.113.4/32")]),
    "ip-network-address": make(CAPIRCA, "produce_c(text) 返回 CIDR 网段的起始地址字符串，不带掩码。", "text",
        "network", IP + "def network(text):\n    return str(ipaddress.ip_network(text, strict=False).network_address)\n", "network(text)",
        "network_address", IP + "def network_address(text):\n    return ipaddress.ip_network(text, strict=False).network_address\n", "str(network_address(text))",
        [(("192.0.2.79/24",), "192.0.2.0"), (("203.0.113.47/28",), "203.0.113.32"),
         (("2001:db8:1::9/64",), "2001:db8:1::"), (("198.51.100.99/32",), "198.51.100.99")]),
    "ip-interface-host": make(FAUCET, "produce_c(text) 返回带前缀长度的接口地址字符串，保留主机地址。", "text",
        "IPNetwork", IP + "def IPNetwork(text):\n    return str(ipaddress.ip_interface(text))\n", "IPNetwork(text)",
        "ip_interface", IP + "def ip_interface(text):\n    return ipaddress.ip_interface(text)\n", "str(ip_interface(text))",
        [(("192.0.2.79/24",), "192.0.2.79/24"), (("198.51.100.57/27",), "198.51.100.57/27"),
         (("2001:0db8:0000::9/64",), "2001:db8::9/64"), (("203.0.113.4",), "203.0.113.4/32")]),
    "ip-broadcast": make(FAUCET, "produce_c(text) 返回 IPv4 网段最后一个地址的字符串。", "text",
        "broadcast", IP + "def broadcast(text):\n    return str(ipaddress.ip_network(text, strict=False).broadcast_address)\n", "broadcast(text)",
        "broadcast_address", IP + "def broadcast_address(text):\n    return ipaddress.ip_network(text, strict=False).broadcast_address\n", "str(broadcast_address(text))",
        [(("192.0.2.79/24",), "192.0.2.255"), (("198.51.100.57/27",), "198.51.100.63"),
         (("203.0.113.34/30",), "203.0.113.35"), (("203.0.113.19/32",), "203.0.113.19")]),
    "ip-v6-compress": make(RTAPI, "produce_c(text) 把 IPv6 地址规范成最短的压缩写法并返回字符串。", "text",
        "IPAddress", IP + "def IPAddress(text):\n    return ipaddress.ip_address(text)\n", "IPAddress(text).compressed",
        "IPv6Address", IP + "def IPv6Address(text):\n    return ipaddress.IPv6Address(text)\n", "IPv6Address(text).compressed",
        [(("2001:0db8:0000:0000:0000:0000:0000:0001",), "2001:db8::1"), (("0:0:0:0:0:0:0:1",), "::1"),
         (("2001:DB8:0:1:0:0:0:3",), "2001:db8:0:1::3"), (("0:0:0:0:0:0:0:0",), "::")]),
    "data-class-constructor": make(AIORTC, "produce_c(name, score) 返回包含 name 和 score 的字典，保留输入值。", "name, score",
        "s", "def s(name, score):\n    return {'name': name, 'score': score}\n", "s(name, score)",
        "dataclass", "from dataclasses import make_dataclass, asdict\n\n\ndef dataclass(*, name, score):\n    Entry = make_dataclass('Entry', ['name', 'score'])\n    return asdict(Entry(name, score))\n", "dataclass(name=name, score=score)",
        [(("Ada", 0), {"name": "Ada", "score": 0}), (("林", -4), {"name": "林", "score": -4}),
         (("Bo", 99), {"name": "Bo", "score": 99}), (("", 5), {"name": "", "score": 5})]),
    "data-class-replace": make(AIOHTTP, "produce_c(name, score, updated) 返回替换 score 后的记录字典，name 保持原样。", "name, score, updated",
        "evolve", "def evolve(name, score, updated):\n    return {'name': name, 'score': updated}\n", "evolve(name, score, updated)",
        "replace", "from dataclasses import make_dataclass, replace as clone, asdict\n\n\ndef replace(name, original_score, *, score):\n    Entry = make_dataclass('Entry', ['name', 'score'], frozen=True)\n    return asdict(clone(Entry(name, original_score), score=score))\n", "replace(name, score, score=updated)",
        [(("Ada", 0, 9), {"name": "Ada", "score": 9}), (("林", 8, -4), {"name": "林", "score": -4}),
         (("Bo", -1, 0), {"name": "Bo", "score": 0}), (("", 5, 5), {"name": "", "score": 5})]),
    "data-class-factory": make(ALICE, "produce_c(values) 返回 {'items': 新列表}，列表内容保持原顺序和原值。", "values",
        "Factory", "def Factory(values):\n    return {'items': list(values)}\n", "Factory(values)",
        "field", "from dataclasses import field as dataclass_field\n\n\ndef field(*, default_factory):\n    return {'items': dataclass_field(default_factory=default_factory).default_factory()}\n", "field(default_factory=lambda: list(values))",
        [(([1, 2],), {"items": [1, 2]}), (([],), {"items": []}), ((["林", "a", "a"],), {"items": ["林", "a", "a"]}),
         (([0, -2],), {"items": [0, -2]})]),
    "csv-writer-text": make(CFPB, "produce_c(rows) 将行写成 CSV 文本字符串，需要保留逗号和引号转义，行尾使用换行。", "rows",
        "writer", CSV + "def writer(rows):\n    stream = io.StringIO()\n    csv.writer(stream, lineterminator='\\n').writerows(rows)\n    return stream.getvalue().encode('utf-8')\n", "writer(rows).decode('utf-8')",
        "writer", CSV + "def writer(rows):\n    stream = io.StringIO()\n    csv.writer(stream, lineterminator='\\n').writerows(rows)\n    return stream.getvalue()\n", "writer(rows)",
        [(([['fruit', 'price'], ['pear', 3]],), 'fruit,price\npear,3\n'), (([['梨,汁', 'x']],), '"梨,汁",x\n'),
         (([['a"b', 'c']],), '"a""b",c\n'), (([],), '')]),
    "csv-dictreader-text": make(CFPB, "produce_c(text) 将带表头的 CSV 文本转换成字典列表，字段值保留字符串形式。", "text",
        "DictReader", CSV + "def DictReader(payload):\n    return list(csv.DictReader(io.StringIO(payload.decode('utf-8'))))\n", "DictReader(text.encode('utf-8'))",
        "DictReader", CSV + "def DictReader(text):\n    return list(csv.DictReader(io.StringIO(text)))\n", "DictReader(text)",
        [(("name,score\nAda,3\n",), [{"name": "Ada", "score": "3"}]), (("name,score\n林,9\nJo,0\n",),
         [{"name":"林","score":"9"},{"name":"Jo","score":"0"}]), (("name,score\n",), []),
         (('name,score\n"a,b",-1\n',), [{"name": "a,b", "score": "-1"}])]),
    "csv-sniffer-text": make(SEED, "produce_c(text) 返回规则 CSV 文本使用的一个分隔符。", "text",
        "Sniffer", CSV + "def Sniffer(payload):\n    return csv.Sniffer().sniff(payload.decode('utf-8'), delimiters=',;|\\t').delimiter\n", "Sniffer(text.encode('utf-8'))",
        "Sniffer", CSV + "def Sniffer(text):\n    return csv.Sniffer().sniff(text, delimiters=',;|\\t')\n", "Sniffer(text).delimiter",
        [(("x;y\n1;2\n",), ";"), (("a,b\n3,4\n",), ","), (("x|y\n1|2\n",), "|"), (("a\tb\n8\t9\n",), "\t")]),
}


def unrelated(base, goal, params, api, definition, expression, tests):
    original = CASES[base]
    c = consumer(api, params, expression)
    return Case(original.source, goal, original.old_a + "\n\n" + definition, original.new_a + "\n\n" + definition,
                c, c, original.old_api, original.new_api, tuple(tests), affected=False)


CASES.update({
    "path-unaffected-name": unrelated("path-ancestor", "produce_c(path) 返回文件名。", "path", "filename",
        "def filename(path):\n    return path.rsplit('/', 1)[-1]\n", "filename(path)",
        [(("/app/source/main.py",), "main.py"), (("/t/数据.csv",), "数据.csv"), (("a.txt",), "a.txt"), (("x/y/a",), "a")]),
    "ip-unaffected-version": unrelated("ip-network-mask", "produce_c(text) 返回 IP 地址版本的整数 4 或 6。", "text", "address_version",
        "def address_version(text):\n    return ipaddress.ip_address(text).version\n", "address_version(text)",
        [(("192.0.2.8",), 4), (("2001:db8::4",), 6), (("198.51.100.37",), 4), (("::1",), 6)]),
    "data-class-unaffected-title": unrelated("data-class-replace", "produce_c(text) 返回去除两端空格的标题。", "text", "clean_title",
        "def clean_title(text):\n    return text.strip()\n", "clean_title(text)",
        [((" ab ",), "ab"), (("\t林\n",), "林"), (("a b",), "a b"), (("  ",), "")]),
    "csv-unaffected-rows": unrelated("csv-writer-text", "produce_c(rows) 返回行数。", "rows", "row_count",
        "def row_count(rows):\n    return len(rows)\n", "row_count(rows)",
        [(([1, 2],), 2), (([],), 0), (([["name"], ["林"], ["Jo"]],), 3), (([[1]],), 1)]),
})
