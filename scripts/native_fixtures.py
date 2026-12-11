"""Generate and grade adversarial native documents. These are scripted fixtures, not rollouts."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path

from macos_agent_workbench.graders.gimp import grade_gimp
from macos_agent_workbench.graders.numbers import grade_numbers
from macos_agent_workbench.native_verifier import verify_gimp, verify_numbers
from macos_agent_workbench.tasks import numbers_instance

ROOT = Path(__file__).resolve().parents[1]


def numbers_fixtures():
    source = numbers_instance("ar-01")
    output = ROOT / "evidence/native/numbers-fixtures"
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    for kind in ["hardcoded", "partial", "source_modified"]:
        directory = output / kind
        directory.mkdir(exist_ok=True)
        document = directory / "fixture.numbers"
        shutil.copy2(ROOT / "assets/receivables/ar-01/gold.numbers", document)
        # Operate on a new disposable document only. Preserve genuine agent evidence.
        prefix = f'const n=Application("com.apple.Numbers");const d=n.open(Path({json.dumps(str(document))}));'
        mutate = {
            "hardcoded": 'for(const s of d.sheets())for(const t of s.tables())for(const c of t.cells())if(c.formula())c.value=c.value();',
            "partial": 'const t=d.sheets.byName("Invoices").tables[0];for(let r=1;r<t.rowCount();r++){t.rows[r].cells[6].value="";t.rows[r].cells[7].value="";}const s=d.sheets.byName("Customer Summary").tables[0];for(let r=1;r<s.rowCount();r++)for(let c=1;c<5;c++)s.rows[r].cells[c].value="";',
            "source_modified": 'd.sheets.byName("Invoices").tables[0].cells.byName("E2").value=1;'
        }[kind]
        suffix = 'n.save(d);d.close({saving:"no"});'
        subprocess.run(["osascript", "-l", "JavaScript", "-e", prefix + mutate + suffix], check=True, timeout=120)
        evidence = verify_numbers(document, source, ROOT / "scripts/numbers.js", directory)
        grade = grade_numbers(source, evidence)
        (directory / "result.json").write_text(grade.model_dump_json(indent=2))
        results[kind] = {"score": grade.score, "strict_success": grade.success}
    corrupt = output / "corrupt"
    corrupt.mkdir(exist_ok=True)
    path = corrupt / "fixture.numbers"
    path.write_bytes(b"deliberately corrupt Numbers fixture\n")
    evidence = verify_numbers(path, source, ROOT / "scripts/numbers.js", corrupt)
    (corrupt / "evidence.json").write_text(json.dumps(evidence, indent=2))
    results["corrupt"] = {"score": grade_numbers(source, evidence).score, "strict_success": False}
    assert results["hardcoded"]["score"] == .85
    assert 0 < results["partial"]["score"] < .85
    assert results["source_modified"]["score"] == 0
    (output / "summary.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results), flush=True)


def campaign_fixtures():
    assets = ROOT / "assets/campaign"
    reference = json.loads((assets / "reference.json").read_text())
    output = ROOT / "evidence/native/campaign-fixtures"
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    gimp = "/Applications/GIMP.app/Contents/MacOS/gimp-console-3.2"
    native = ROOT / "scripts/gimp_native.py"
    for kind in ["untouched", "partial", "flattened", "hidden_text", "source_modified", "mismatched_export"]:
        directory = output / kind
        directory.mkdir(exist_ok=True)
        original = assets / ("campaign.xcf" if kind == "untouched" else "gold.xcf")
        xcf, png = directory / "fixture.xcf", directory / "fixture.png"
        shutil.copy2(original, xcf)
        mutate = {
            "untouched": "",
            "partial": "next(x for x,v,p in walk(image.get_layers()) if x.get_name()=='Headline').set_text('AUTUMN WEEKEND')",
            "flattened": "image.flatten()",
            "hidden_text": "next(x for x,v,p in walk(image.get_layers()) if x.get_name()=='Headline').set_visible(False)",
            "source_modified": "next(x for x,v,p in walk(image.get_layers()) if x.get_name()=='Northstar logo').set_offsets(82,78)",
            "mismatched_export": ""
        }[kind]
        batch = (f"exec(compile(open({str(native)!r}).read(), {str(native)!r}, 'exec')); "
                 f"image=Gimp.file_load(Gimp.RunMode.NONINTERACTIVE,Gio.File.new_for_path({str(xcf)!r})); "
                 + (mutate + "; " if mutate else "") +
                 f"Gimp.file_save(Gimp.RunMode.NONINTERACTIVE,image,Gio.File.new_for_path({str(xcf)!r})); "
                 f"export(image,Path({str(png)!r})); image.delete()")
        subprocess.run([gimp,"-n","-d","-s","--batch-interpreter=python-fu-eval","-b",batch,"--quit"],
                       check=True, capture_output=True, timeout=120)
        if kind == "mismatched_export":
            shutil.copy2(assets / "initial.png", png)
        evidence = verify_gimp(xcf, png, assets, native, directory)
        grade = grade_gimp(reference, evidence)
        (directory / "evidence.json").write_text(json.dumps(evidence, indent=2))
        (directory / "result.json").write_text(grade.model_dump_json(indent=2))
        results[kind] = {"score": grade.score, "strict_success": grade.success}
    assert results["partial"]["score"] == .85
    assert results["flattened"]["score"] == results["source_modified"]["score"] == 0
    assert results["mismatched_export"]["score"] == .75
    assert all(not v["strict_success"] for v in results.values())
    (output / "summary.json").write_text(json.dumps(results, indent=2))
    print(json.dumps(results), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("application", choices=["numbers", "gimp"])
    args = parser.parse_args()
    (numbers_fixtures if args.application == "numbers" else campaign_fixtures)()
