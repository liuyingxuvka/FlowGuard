"""Only fixed synthetic controls. Do not pass real project paths to this script."""

import ast
from contextlib import closing
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

LANE = Path(__file__).resolve().parent
sys.path.insert(0, str(LANE / "reference"))

from flowguard.intent.model_views import zod_bounds
from flowguard.structure import build
from flowguard.structure.readers.common import parse, walk
from flowguard.structure.readers.ecma import operator
from flowguard.structure.readers.prisma import is_column, read

PY = """from dataclasses import dataclass
from pydantic import BaseModel

@dataclass
class Record:
    score: int
    note: str | None = None

class Payload(BaseModel):
    field: str | None

def proven_read(row: Record):
    return getattr(row, 'score', 0)

def deliberately_optional(row: Record):
    return getattr(row, 'note', '')

def two_argument_read(row: Record):
    return getattr(row, 'score')

def untyped_read(row):
    return getattr(row, 'score', 0)

def version_sensitive_read(row: Payload):
    return getattr(row, 'field', '')
"""
TS = """import type { Order } from '@prisma/client'
import { z } from 'zod'
export const toy = z.object({
  score: z.number().min(0),
  optionalScore: z.number().min(0).optional(),
  nullableScore: z.number().min(0).nullable()
})
export function readNamed(row: Order) { return row.score ?? 0 }
export function readUnknown(row: object) { return row['score'] ?? 0 }
"""
PRISMA = """model Order {
  id String @id
  score Int
  label String?
}
"""


def getter_defaults():
    for node in ast.walk(ast.parse(PY)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) == 3
                and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
            yield node.lineno, node.args[1].value


def python_counts(graph):
    rows = {(item["line"], item["field"]): item["model"]
            for item in graph.field_reads() if item["method"] == "getattr"}
    with_default = dict(getter_defaults())
    return {
        "syntax_occurrences_with_default": len(with_default),
        "map_getattr_rows": len(rows),
        "typed_unique_required_dataclass_control": sum(
            field == "score" and model == "Record" and line in with_default
            for (line, field), model in rows.items()),
        "typed_known_optional_dataclass_control": sum(
            field == "note" and model == "Record" and line in with_default
            for (line, field), model in rows.items()),
        "typed_pydantic_requiredness_unproven": sum(
            model == "Payload" and line in with_default for (line, _), model in rows.items()),
        "syntax_default_without_field_binding": sum((line, key) not in rows for line, key in with_default.items()),
        "map_rows_without_default_operand": sum(line not in with_default for line, _ in rows),
    }


def main():
    assert Path(sys.modules["flowguard"].__file__).resolve().is_relative_to(LANE / "reference")
    schema = read(PRISMA)
    models = {model["name"] for model in schema["models"]}
    columns = [field for model in schema["models"] for field in model["fields"] if is_column(field, models)]
    _, tree = parse(TS.encode(), "typescript")
    assert not tree.root_node.has_error and not schema["errors"]
    with TemporaryDirectory(dir=LANE / "tmp") as temporary:
        work = Path(temporary)
        root = work / "synthetic-project"
        root.mkdir()
        (root / "demo.py").write_text(PY, encoding="utf-8")
        (root / "demo.ts").write_text(TS, encoding="utf-8")
        (root / "schema.prisma").write_text(PRISMA, encoding="utf-8")
        with closing(build(root, store_path=work / "synthetic.sqlite", workers=1)) as graph:
            result = {
                "kind": "synthetic-control-only",
                "python": python_counts(graph),
                "prisma": {
                    "non_null_column_declarations": sum(not field["optional"] for field in columns),
                    "optional_column_declarations": sum(field["optional"] for field in columns),
                },
                "ts": {
                    "nullish_default_syntax_occurrences": sum(operator(node) == "??" for node in walk(tree.root_node)),
                    "zod_number_keys_with_bounds_including_optional_and_nullable": len(zod_bounds(graph, schema="toy")),
                },
            }
    print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
