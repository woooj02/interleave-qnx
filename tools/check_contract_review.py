#!/usr/bin/env python3
"""Browser QA using real Linux-generated search data, without target or video work."""
import argparse
import json
import shutil
import sys
from pathlib import Path
from interleave.artifacts import prepare_empty_directory
from interleave.cli import main
from interleave.contract_review import write_contract_review

ROOT=Path(__file__).resolve().parents[1]


def check(output):
    from playwright.sync_api import sync_playwright
    prepare_empty_directory(output)
    images=output/"images";images.mkdir()
    sample=json.loads((ROOT/"examples/recovery-contracts/fresh-samples.json").read_text())
    all_events=json.loads((ROOT/"examples/recovery-contracts/all-fresh-events.json").read_text())
    cases={};configs=output/"configs";configs.mkdir()
    for name,policy,bounds in (("repaired",sample,{}),("limited",sample,dict(max_trials=8)),("missing",all_events,dict(max_restarts=0))):
        root=output/name
        paths=[]
        for phase,variant in (("before","fixed" if name=="missing" else "faulty"),("candidate","fixed")):
            path=configs/f"{name}-{phase}.json"
            path.write_text(json.dumps(dict(schema_version=1,scenario="gateway",variant=variant,bounds=bounds)))
            paths.append(path)
        policy_path=configs/f"{name}-policy.json";policy_path.write_text(json.dumps(policy))
        code=main(["--build-dir",str(ROOT/"build"),"verify",str(paths[0]),str(paths[1]),"--recovery-contract",str(policy_path),"--output",str(root)])
        assert code=={"repaired":0,"limited":2,"missing":1}[name]
        state=json.loads((root/"verification.json").read_text())
        assert state["reproduction_rate"]=="20/20"
        cases[name]=root/"review/index.html"
    missing_receipt=output/"unreplayed"
    shutil.copytree(output/"repaired/before",missing_receipt/"before")
    (missing_receipt/"before/replay.json").unlink()  # Test-only copy; original measured evidence stays intact.
    write_contract_review(missing_receipt/"before/report.json",output/"repaired/candidate/report.json",missing_receipt/"review")
    cases["unreplayed"]=missing_receipt/"review/index.html"
    quickstart=output/"quickstart"
    assert main(["quickstart","--no-open","--output",str(quickstart)])==0
    sys.path.insert(0,str(ROOT/"examples/mqtt"))
    from recovery import exercise as mqtt_exercise
    from multi_recovery import exercise as multi_exercise
    service=output/"service";mqtt_exercise(service)
    window_cases={"repaired":service/"repair/review/index.html"}
    multiple=output/"service-readers";multi_exercise(multiple)
    window_cases["multiple-readers"]=multiple/"repair-events-reset/review/index.html"
    for name,candidate,expected in (("unfixed",service/"retained.json",1),("incompatible",service/"changed-input.json",2)):
        if name=="incompatible":
            changed=json.loads((service/"fresh.json").read_text())
            changed["publisher"]["publications"][0]["value"]=-1
            changed["provenance"]["kind"]="test-only changed-input control"
            candidate.write_text(json.dumps(changed))
        folder=service/name
        assert main(["recovery-compare",str(service/"retained.json"),str(candidate),"--contract",str(service/"live-events-contract.json"),"--output",str(folder)])==expected
        window_cases[name]=folder/"review/index.html"
    checks=[]
    window_checks=[]
    quickstart_checks=[]
    with sync_playwright() as p:
        browser=p.chromium.launch()
        try:
            for width,height in ((1440,1000),(1024,900),(390,844)):
                page=browser.new_page(viewport=dict(width=width,height=height),reduced_motion="reduce")
                errors=[];page.on("pageerror",lambda error:errors.append(str(error)))
                page.goto((quickstart/"review/index.html").resolve().as_uri())
                page.get_by_role("heading",level=1).wait_for()
                assert "Unchanged upstream code" in page.get_by_role("heading",level=1).inner_text()
                assert page.locator('.fact-relation').inner_text().startswith("Trial ")
                for stage in ("registry","failure","search","reduce","replay","repair"):
                    page.locator(f'button.nav-item[data-stage="{stage}"]').click()
                    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),f"Quickstart overflow: {stage}/{width}"
                    if stage=="failure":
                        page.locator(".fact-relation",has_text="is not after").wait_for(timeout=5000)
                    quickstart_checks.append(dict(stage=stage,width=width,passed=True))
                    if stage in {"registry","failure"} and width in {1440,390}:
                        page.screenshot(path=str(images/f"quickstart-{stage}-{width}.png"),full_page=True)
                assert not errors,errors
                page.close()
            for name,path in cases.items():
                for width,height in ((1440,1000),(1024,900),(390,844)):
                    page=browser.new_page(viewport=dict(width=width,height=height),reduced_motion="reduce")
                    errors=[];page.on("pageerror",lambda error:errors.append(str(error)))
                    page.goto(path.resolve().as_uri())
                    page.get_by_role("heading",level=1).wait_for()
                    for stage in ("failure","search","reduce","replay","repair"):
                        page.locator(f'button.nav-item[data-stage="{stage}"]').click()
                        assert page.locator(f'button.nav-item[data-stage="{stage}"]').get_attribute("aria-selected")=="true"
                        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),f"Overflow: {name}/{stage}/{width}"
                        broken=page.evaluate("""() => [...document.querySelectorAll('.card .metric')].flatMap(el => {
                          const node=el.firstChild;if(!node||node.nodeType!==Node.TEXT_NODE)return [];
                          return [...node.textContent.matchAll(/[A-Za-z]{5,}/g)].filter(word => {
                            const range=document.createRange();range.setStart(node,word.index);range.setEnd(node,word.index+word[0].length);
                            return range.getClientRects().length>1;
                          }).map(word=>word[0]);
                        })""")
                        assert not broken,f"Words split inside metrics: {broken}"
                        if stage=="repair":
                            text=page.get_by_role("heading",level=1).inner_text()
                            assert ("passes" in text)==(name in {"repaired","unreplayed"}),text
                        if stage=="replay":
                            if name=="unreplayed":
                                assert "not recorded" in page.get_by_role("heading",level=1).inner_text()
                            else:
                                assert "20/20" in page.locator('main').inner_text()
                        if stage=="failure" and name=="missing":
                            assert "required event" in page.get_by_role("heading",level=1).inner_text()
                        if stage=="failure" and name=="repaired":
                            assert "is not after" in page.locator('.fact-relation').inner_text()
                        if (name=="repaired" and width==1440 and stage in {"failure","repair"}) or (width==390 and stage==("failure" if name=="missing" else "repair")):
                            page.screenshot(path=str(images/f"{name}-{stage}-{width}.png"),full_page=True)
                        checks.append(dict(case=name,stage=stage,width=width,passed=True))
                    page.locator('button.nav-item[data-stage="failure"]').click()
                    page.get_by_role("button",name="Inspect the failing order ↘",exact=True).click()
                    assert page.locator('#trace-wrap').evaluate('(element) => element === document.activeElement')
                    assert page.evaluate("""() => {
                      const row=document.querySelector('.trace-wrap tr.selected'),pane=document.querySelector('.trace-wrap');
                      const a=row.getBoundingClientRect(),b=pane.getBoundingClientRect();return a.top<b.bottom&&a.bottom>b.top;
                    }"""),"Selected grant is outside its visible timeline"
                    start=page.locator('#grant').input_value()
                    page.get_by_role("button",name="Next →",exact=True).click()
                    assert page.locator('#grant').input_value()!=start
                    page.get_by_role("button",name="Evidence & scope").click()
                    assert page.locator('#scope-panel').is_visible()
                    page.keyboard.press("Escape")
                    assert page.locator('#scope-panel').is_hidden()
                    page.locator('button.nav-item[data-stage="failure"]').focus()
                    page.keyboard.press("ArrowRight" if width<=720 else "ArrowDown")
                    assert page.locator('button.nav-item[data-stage="search"]').get_attribute("aria-selected")=="true"
                    assert not errors,errors
                    page.close()
            for name,path in window_cases.items():
                for width,height in ((1440,1000),(1024,900),(390,844)):
                    page=browser.new_page(viewport=dict(width=width,height=height),reduced_motion="reduce")
                    errors=[];page.on("pageerror",lambda error:errors.append(str(error)))
                    page.goto(path.resolve().as_uri())
                    page.get_by_role("heading",level=1).wait_for()
                    for stage in ("failure","candidate","policy"):
                        page.locator(f'button.nav-item[data-stage="{stage}"]').click()
                        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"),f"Window overflow: {name}/{stage}/{width}"
                        if stage=="candidate":
                            assert ("passes this observation window" in page.get_by_role("heading",level=1).inner_text())==(name in {"repaired","multiple-readers"})
                            if name not in {"repaired","multiple-readers"}:
                                assert "This comparison has not established a repair." in page.locator('main').inner_text()
                        if stage=="failure" and name=="multiple-readers":
                            rows=page.locator('.panel').filter(has=page.get_by_role('heading',name='Each reader has its own promise')).locator('tbody tr')
                            assert rows.count()==3
                            assert [row.locator('td').last.inner_text() for row in rows.all()]==['Clean in this window','Violation','Clean in this window']
                        assert page.locator('#platform').inner_text()=="FINITE WINDOWS · RECORDED DATA"
                        window_checks.append(dict(case=name,stage=stage,width=width,passed=True))
                        if (name in {"repaired","multiple-readers"} and width==1440 and stage in {"failure","candidate"}) or (width==390 and stage=="candidate"):
                            page.screenshot(path=str(images/f"window-{name}-{stage}-{width}.png"),full_page=True)
                    page.get_by_role("button",name="Evidence & scope").click();assert page.locator('#scope-panel').is_visible()
                    page.keyboard.press("Escape");assert page.locator('#scope-panel').is_hidden()
                    page.locator('button.nav-item[data-stage="failure"]').focus()
                    page.keyboard.press("ArrowRight" if width<=720 else "ArrowDown")
                    assert page.locator('button.nav-item[data-stage="candidate"]').get_attribute("aria-selected")=="true"
                    assert not errors,errors
                    page.close()
        finally:
            browser.close()
    summary=dict(platform="Linux browser and process execution",viewports=3,cases=len(cases),stage_checks=len(checks),checks=checks,
                 service_cases=len(window_cases),service_stage_checks=len(window_checks),service_checks=window_checks,
                 quickstart_stage_checks=len(quickstart_checks),quickstart_checks=quickstart_checks,
                 scope="Engineering QA screenshots only. No native QNX, public availability, recordings or submission media.")
    (images/"checks.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps({key:value for key,value in summary.items() if key not in {"checks","service_checks","quickstart_checks"}}))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--output",type=Path,required=True)
    check(parser.parse_args().output)
