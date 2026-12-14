"""
Special-case tests for the draft pedestrian rules (analysis/05c_pedestrian_rules_assessment.py).

Pure classification tests: imports the rule module WITHOUT running main(); reads no raw data, no GeoPackage,
no QGIS project, and writes nothing.

Run: .venv\\Scripts\\python.exe tests\\test_pedestrian_rules.py
"""
import importlib.util
import inspect
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
path = Path(__file__).resolve().parents[1] / "analysis" / "05c_pedestrian_rules_assessment.py"
spec = importlib.util.spec_from_file_location("rules05c", path)
rules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rules)   # module top level defines constants/functions only; main() is not called

# structural audit: exactly one definition of each function and one RULE_VERSION
src = path.read_text(encoding="utf-8")
for name in ("explicit_permission", "classify", "self_test", "clip_way_pieces", "is_boundary_id",
             "component_breakdown", "boundary_self_test", "components", "explicit_transformer", "main"):
    n = src.count(f"\ndef {name}(")
    print(f"definition count {name:20s} {n}")
    assert n == 1, name
assert src.count("\nRULE_VERSION =") == 1
assert "def zone_pieces(" not in src, "old node-run method still present"
print("RULE_VERSION:", rules.RULE_VERSION)
assert "main(" not in inspect.getsource(rules.classify)

results = rules.self_test() + rules.boundary_self_test()
for name, ok, msg in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name:70s} {msg}")
failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)}/{len(results)} special-case tests passed")
sys.exit(1 if failed else 0)
