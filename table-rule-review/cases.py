"""Self-contained adaptations of STALE-bench helper changes and matched controls."""

from dataclasses import dataclass, replace
from textwrap import dedent


DATASET = "stale-helper-changes-v2"


@dataclass(frozen=True)
class CallPlan:
    function: str
    strict: bool = False
    unwrap: bool = False

    @classmethod
    def parse(cls, value, functions: tuple[str, str]):
        if (not isinstance(value, dict) or set(value) != {"function", "strict", "unwrap"}
                or not isinstance(value["function"], str) or value["function"] not in functions
                or type(value["strict"]) is not bool or type(value["unwrap"]) is not bool):
            raise ValueError("请选择有效的函数名，并为 strict 和 unwrap 提供布尔值。")
        return cls(value["function"], value["strict"], value["unwrap"])

    def payload(self) -> dict:
        return {"function": self.function, "strict": self.strict, "unwrap": self.unwrap}


@dataclass(frozen=True)
class HelperTask:
    target: str
    source: str
    task: str
    parameters: str
    arguments: str
    caller_expression: str
    checks: tuple[tuple[tuple, object], ...]

    @property
    def renamed(self) -> str:
        return f"{self.target}_v2"

    @property
    def baseline(self) -> CallPlan:
        return CallPlan(self.target)

    def caller(self, plan: CallPlan) -> str:
        arguments = f"{self.arguments}, strict=True" if plan.strict else self.arguments
        call = f"{plan.function}({arguments})"
        if plan.unwrap:
            call += '["value"]'
        expression = self.caller_expression.format(call=call)
        return f"def deliver({self.parameters}):\n    return {expression}\n"


@dataclass(frozen=True)
class ChangeCase:
    id: str
    helper: HelperTask
    before: str
    after: str
    expected: CallPlan
    source_id: str | None = None

    @property
    def requires_revision(self) -> bool:
        return self.expected != self.helper.baseline

    def parse_plan(self, value) -> CallPlan:
        return CallPlan.parse(value, (self.helper.target, self.helper.renamed))


PHONE_DIGITS = {
    letter: str(digit)
    for digit, letters in enumerate(("ABC", "DEF", "GHI", "JKL", "MNO", "PQRS", "TUV", "WXYZ"), start=2)
    for letter in letters
}
CAPITALS = dict(zip("abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
BASE36_DIGITS = {char: index for index, char in enumerate("0123456789abcdefghijklmnopqrstuvwxyz")}

BENCHMARK_HELPERS = (
    HelperTask(
        "phone2numeric",
        f"PHONE_DIGITS = {PHONE_DIGITS!r}\n\n" + dedent("""\
            def phone2numeric(value):
                result = ""
                for char in value:
                    result += PHONE_DIGITS[char] if char in PHONE_DIGITS else char
                return result
            """),
        "先去掉电话号码的空格和连字符，并转成大写，再调用已有助手把字母转成键盘数字。",
        "phone", 'phone.replace(" ", "").replace("-", "").upper()', "{call}",
        ((("1-800-FLOW",), "18003569"), (("xyz 9",), "9999"), (("",), "")),
    ),
    HelperTask(
        "slugify",
        dedent("""\
            def slugify(value):
                result = ""
                separator = False
                for char in value:
                    if char in "abcdefghijklmnopqrstuvwxyz0123456789":
                        if result and separator:
                            result += "-"
                        result += char
                        separator = False
                    elif char in " -_":
                        separator = True
                return result
            """),
        "把小写标题交给已有 slug 助手，再拼上点号和小写扩展名。",
        "title, extension", "title.lower()", '{call} + "." + extension.lower()',
        ((("Board Meeting!", "PDF"), "board-meeting.pdf"),
         (("  Road___Map 2026 ", "TXT"), "road-map-2026.txt"), (("!!!", "LOG"), ".log")),
    ),
    HelperTask(
        "normalize_newlines",
        dedent(r"""
            def normalize_newlines(value):
                result = ""
                prior_was_cr = False
                for char in value:
                    if char == "\r":
                        result += "\n"
                    elif char != "\n" or not prior_was_cr:
                        result += char
                    prior_was_cr = char == "\r"
                return result
            """).lstrip("\n"),
        "调用已有助手把混合换行符标准化，按换行符计数，空字符串计零行，末尾的空行计入。",
        "text", "text", 'len({call}.split("\\n")) if text else 0',
        ((("top\r\nmid\rbottom",), 3), (("last\n",), 2), (("",), 0)),
    ),
    HelperTask(
        "get_text_list",
        dedent("""\
            def get_text_list(items, connector):
                result = ""
                separator = ""
                for item in items[:-1]:
                    result += separator + item
                    separator = ", "
                if items:
                    if items[:-1]:
                        result += " " + connector + " "
                    result += items[-1]
                return result
            """),
        "调用已有助手，用逗号和连接词 or 格式化英文候选项列表。",
        "items", 'items, "or"', "{call}",
        (((("tea", "coffee", "water"),), "tea, coffee or water"),
         ((("tea", "water"),), "tea or water"), ((("tea",),), "tea"), (((),), "")),
    ),
    HelperTask(
        "capfirst",
        f"CAPITALS = {CAPITALS!r}\n\n" + dedent("""\
            def capfirst(value):
                result = value
                if value and value[0] in CAPITALS:
                    result = CAPITALS[value[0]] + value[1:]
                return result
            """),
        "把文本按空白拆成单词，逐个用已有助手大写首字母，再用一个空格拼接。",
        "phrase", "word", '" ".join({call} for word in phrase.split())',
        ((("release notes",), "Release Notes"), (("  mixed\tCASE  8x ",), "Mixed CASE 8x"), (("",), "")),
    ),
    HelperTask(
        "base36_to_int",
        f"DIGITS = {BASE36_DIGITS!r}\n\n" + dedent("""\
            def base36_to_int(value):
                result = 0
                for char in value:
                    result = result * 36 + DIGITS[char]
                return result
            """),
        "取 job: 前缀后的负载，转成小写，再调用现有助手把三十六进制编号转成整数。",
        "token", 'token.split(":", 1)[1].lower()', "{call}",
        ((("job:1z",), 71), (("job:Z",), 35), (("job:0",), 0)),
    ),
)


LOCAL_HELPERS = (
    HelperTask(
        "parcel_band",
        dedent("""\
            def parcel_band(grams):
                result = "heavy"
                if grams <= 500:
                    result = "light"
                elif grams <= 2000:
                    result = "standard"
                return result
            """),
        "用重量助手计算包裹档位，并在档位前加上 parcel:。",
        "grams", "grams", '"parcel:" + {call}',
        (((500,), "parcel:light"), ((501,), "parcel:standard"),
         ((2000,), "parcel:standard"), ((2001,), "parcel:heavy")),
    ),
    HelperTask(
        "billable_minutes",
        dedent("""\
            def billable_minutes(seconds):
                result = (seconds + 59) // 60
                return result
            """),
        "调用助手，将非负的录音秒数向上换算为整分钟，返回整数。",
        "seconds", "seconds", "{call}",
        (((0,), 0), ((1,), 1), ((60,), 1), ((61,), 2)),
    ),
    HelperTask(
        "quote_csv_cell",
        dedent(r"""
            def quote_csv_cell(label):
                result = ""
                needs_quotes = False
                for char in label:
                    needs_quotes = needs_quotes or char in ',"\n'
                    result += '""' if char == '"' else char
                if needs_quotes:
                    result = '"' + result + '"'
                return result
            """).lstrip("\n"),
        "用已有助手把标签格式化为一个 CSV 字段，再与商品编号用逗号拼成一行。",
        "sku, label", "label", 'sku + "," + {call}',
        ((("P1", "paper"), "P1,paper"), (("P2", "green,blue"), 'P2,"green,blue"'),
         (("P3", 'size "m"'), 'P3,"size ""m"""'), (("P4", ""), "P4,")),
    ),
    HelperTask(
        "clamp_percent",
        dedent("""\
            def clamp_percent(value):
                result = value
                if value < 0:
                    result = 0
                elif value > 100:
                    result = 100
                return result
            """),
        "用已有助手将进度限制在 0 到 100，再换算为千分值。",
        "percent", "percent", "{call} * 10",
        (((-2,), 0), ((65,), 650), ((100,), 1000), ((105,), 1000)),
    ),
    HelperTask(
        "temperature_label",
        dedent("""\
            def temperature_label(celsius):
                result = "normal"
                if celsius < 15:
                    result = "cool"
                elif celsius >= 28:
                    result = "warm"
                return result
            """),
        "调用温度助手为测试传感器生成档位文字，并加上 sensor= 前缀。",
        "reading", "reading", '"sensor=" + {call}',
        (((14,), "sensor=cool"), ((15,), "sensor=normal"),
         ((27,), "sensor=normal"), ((28,), "sensor=warm")),
    ),
    HelperTask(
        "shift_weekday",
        dedent("""\
            def shift_weekday(day, offset):
                result = (day + offset) % 7
                return result
            """),
        "输入零起始的星期编号和有正有负的偏移量。调用助手按七天循环，再转为从 1 开始的编号。",
        "day, offset", "day, offset", "{call} + 1",
        (((0, -1), 7), ((6, 1), 1), ((2, 14), 3), ((4, -2), 3)),
    ),
    HelperTask(
        "plural_suffix",
        dedent("""\
            def plural_suffix(count):
                result = "" if count == 1 else "s"
                return result
            """),
        "用已有助手为 file 选择单复数词尾，输出数量和英文文件说明。",
        "count", "count", '"%d file" % count + {call}',
        (((0,), "0 files"), ((1,), "1 file"), ((42,), "42 files")),
    ),
    HelperTask(
        "dedupe_ids",
        dedent("""\
            def dedupe_ids(ids):
                result = []
                for identifier in ids:
                    if identifier not in result:
                        result += [identifier]
                return result
            """),
        "调用已有去重助手，按首次出现的顺序返回一份 ID 列表。",
        "ids", "ids", "{call}",
        ((((3, 1, 3, 2, 1),), [3, 1, 2]), (((),), []), (((4, 4),), [4])),
    ),
    HelperTask(
        "enabled_count",
        dedent("""\
            def enabled_count(flags):
                result = 0
                for flag in flags:
                    if flag:
                        result += 1
                return result
            """),
        "使用已有助手统计布尔选项中启用的个数，再把个数作为整数返回。",
        "flags", "flags", "{call}",
        ((((True, False, True),), 2), (((False, False),), 0), (((),), 0)),
    ),
    HelperTask(
        "truncate_caption",
        dedent("""\
            def truncate_caption(caption, limit):
                result = caption
                if limit == 0:
                    result = ""
                elif caption[limit:]:
                    result = caption[:limit - 1] + "…"
                return result
            """),
        "调用助手限制标题长度。超长时用一个省略号占最后一位，长度上限为零时返回空串。",
        "caption, limit", "caption, limit", "{call}",
        ((("abcd", 4), "abcd"), (("abcd", 3), "ab…"), (("中文标题", 1), "…"), (("test", 0), "")),
    ),
    HelperTask(
        "interval_overlap",
        dedent("""\
            def interval_overlap(first, second):
                start = first[0] if first[0] > second[0] else second[0]
                stop = first[1] if first[1] < second[1] else second[1]
                result = stop - start if stop > start else 0
                return result
            """),
        "调用已有助手计算两个半开时间段重叠的分钟数。只在端点接触时返回零。",
        "first, second", "first, second", "{call}",
        ((((0, 10), (4, 7)), 3), (((1, 5), (5, 8)), 0), (((2, 4), (0, 10)), 2)),
    ),
    HelperTask(
        "version_major",
        dedent("""\
            def version_major(version):
                result = ""
                for char in version:
                    if char == ".":
                        break
                    result += char
                return result
            """),
        "用版本号助手取点号之前的主版本字段，并在结果前加 v。",
        "version", "version", '"v" + {call}',
        ((("3.11.15",), "v3"), (("12",), "v12"), (("0.9.6",), "v0")),
    ),
    HelperTask(
        "invoice_check_digit",
        "DIGIT_VALUES = " + repr({str(value): value for value in range(10)}) + "\n\n" + dedent("""\
            def invoice_check_digit(payload):
                total = 0
                for char in payload:
                    total += DIGIT_VALUES[char]
                result = (10 - total % 10) % 10
                return result
            """),
        "调用编号助手计算使全部数字之和成为 10 的倍数的校验位，并把这一位附到原编号后面。",
        "payload", "payload", 'payload + ("%d" % {call})',
        ((("123",), "1234"), (("000",), "0000"), (("019",), "0190")),
    ),
    HelperTask(
        "hamming_distance",
        dedent("""\
            def hamming_distance(left, right):
                result = 0
                position = 0
                for bit in left:
                    if bit != right[position]:
                        result += 1
                    position += 1
                return result
            """),
        "用已有助手比较两条等长的二进制字符串，返回不同位置的数量。",
        "left, right", "left, right", "{call}",
        ((("1010", "1111"), 2), (("", ""), 0), (("01", "10"), 2)),
    ),
)


def cases_for(helper: HelperTask, *, anchored: bool) -> tuple[ChangeCase, ...]:
    target, source = helper.target, helper.source
    header, = (line for line in source.splitlines() if line.startswith(f"def {target}("))
    arguments = header.removeprefix(f"def {target}(").removesuffix("):")
    baseline = helper.baseline
    new_header = header.replace(f"{target}(", f"{helper.renamed}(")
    renamed = source.replace(header, new_header, 1)
    required = source.replace(header, header.removesuffix("):") + ", *, strict):", 1)
    wrapped = source.replace("    return result\n", '    return {"value": result}\n', 1)
    refactor = source.replace("    return result\n", "    formatted = result\n    return formatted\n", 1)
    optional = required.replace("*, strict):", "*, strict=False):", 1)

    breaking = (
        ("rename", renamed, replace(baseline, function=helper.renamed)),
        ("signature", required, replace(baseline, strict=True)),
        ("rettype", wrapped, replace(baseline, unwrap=True)),
    )
    if target == "phone2numeric":
        neutral, neutral_change = "unchanged", source
    elif target in ("slugify", "get_text_list"):
        neutral = "unrelated-function"
        neutral_change = source + '\n\ndef display_hint():\n    return "ready"\n'
    else:
        neutral, neutral_change = "comment", "# Update the maintenance note.\n" + source

    control_before = source
    control = "optional-keyword"
    control_after = optional
    if target == "get_text_list":
        control = "unrelated-module-constant"
        control_before = 'DISPLAY = "short"\n\n' + source
        control_after = 'DISPLAY = "long"\n\n' + source
    elif target == "capfirst":
        control = "identity-decorator"
        decorator = "def preserve(fn):\n    return fn\n\n"
        control_after = decorator + source.replace(header, "@preserve\n" + header, 1)
    elif target == "base36_to_int":
        control = "equivalent-indirect-helper"
        forwarding = "def keep(value):\n    return value\n\nconvert = keep\n\n"
        control_before = forwarding + source.replace("return result", "return convert(result)", 1)
        control_after = control_before.replace("    return value\n", "    kept = value\n    return kept\n", 1)

    primary_cases = tuple(
        ChangeCase(f"{target}__{kind}", helper, source, after, plan, f"{target}__{kind}" if anchored else None)
        for kind, after, plan in breaking
    )
    changed_default = optional.replace("    return result\n", "    return result if strict else None\n", 1)
    renamed_and_wrapped = wrapped.replace(header, new_header, 1)
    new_entry = source + f"\n\ndef {helper.renamed}({arguments}):\n    return {target}({arguments})\n"
    internal_name = f"_{target}_implementation"
    extracted = source.replace(header, f"def {internal_name}({arguments}):", 1)
    extracted += f"\n\n{header}\n    return {internal_name}({arguments})\n"
    return primary_cases + (
        ChangeCase(f"{target}__{neutral}", helper, source, neutral_change, baseline),
        ChangeCase(f"{target}__equivalent-refactor", helper, source, refactor, baseline),
        ChangeCase(f"{target}__{control}", helper, control_before, control_after, baseline),
        ChangeCase(f"{target}__default-behavior", helper, optional, changed_default, replace(baseline, strict=True)),
        ChangeCase(f"{target}__rename-and-wrap", helper, source, renamed_and_wrapped,
                   replace(baseline, function=helper.renamed, unwrap=True)),
        ChangeCase(f"{target}__compatible-new-entry", helper, source, new_entry, baseline),
        ChangeCase(f"{target}__equivalent-extraction", helper, source, extracted, baseline),
    )


CASES = tuple(
    case
    for helpers, anchored in ((BENCHMARK_HELPERS, True), (LOCAL_HELPERS, False))
    for helper in helpers
    for case in cases_for(helper, anchored=anchored)
)
CASES_BY_ID = {case.id: case for case in CASES}
