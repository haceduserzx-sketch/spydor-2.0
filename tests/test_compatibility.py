"""В исходный файл только чтение. Его код никогда не импортируется и не выполняется."""

import ast
import hashlib
import os
import re
import unittest
from collections import Counter
from pathlib import Path


class Compatibility(unittest.TestCase):
    def test_transfer_map(self):
        inventory = Path("INVENTORY.md").read_text(encoding="utf8")
        transfer = Path("PORTING.md").read_text(encoding="utf8")
        rows = re.findall(
            r"^\| (\d+) \| \x60(\w+)\x60 .*?\[(\d+)\]\(PORTING\.md#p\3\) \|$", inventory, re.M
        )
        definitions = {(int(line), name) for line, name, _ in rows}
        self.assertEqual(len(rows), 160)
        self.assertEqual(len(definitions), 160)
        counts = Counter(group for _, _, group in rows)
        expected = {
            k: int(n)
            for k, n in re.findall(r'^.*id="p(\d+)".*?\| [^|]+ \| (\d+) \|', transfer, re.M)
        }
        self.assertEqual(counts, expected)
        self.assertEqual(len(expected), 24)
        for row in transfer.splitlines():
            if '<a id="p' not in row:
                continue
            references = re.findall(r"\[`(test_\w+)`\]\((tests/test_\w+\.py)\)", row)
            self.assertTrue(references, row)
            for name, test in references:
                self.assertIn("def " + name + "(", Path(test).read_text("utf8"))
        if path := os.getenv("SPYDOR_ORIGINAL"):
            data = Path(path).read_bytes()
            self.assertIn(hashlib.sha256(data).hexdigest().upper(), transfer)
            functions = [
                n
                for n in ast.walk(ast.parse(data))
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            self.assertEqual({(n.lineno, n.name) for n in functions}, definitions)
            self.assertEqual(sum(isinstance(n, ast.AsyncFunctionDef) for n in functions), 100)
            self.assertEqual(sum(len(n.decorator_list) for n in functions), 70)
