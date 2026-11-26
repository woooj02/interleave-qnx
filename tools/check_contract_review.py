#!/usr/bin/env python3
"""Browser QA using real Linux-generated search data, without target or video work."""
import argparse
import json
from pathlib import Path
from interleave.artifacts import prepare_empty_directory
from interleave.contract_review import write_contract_review
from interleave.engine import Campaign
from interleave.process_backend import ProcessBackend
from interleave.recovery_search import context, replay, run

ROOT=Path(__file__).resolve().parents[1]


def check(output):
    from playwright.sync_api import sync_playwright
    prepare_empty_directory(output)
    images=output/"images";images.mkdir()
    sample=json.loads((ROOT/"examples/recovery-contracts/fresh-samples.json").read_text())
    all_events=json.loads((ROOT/"examples/recovery-contracts/all-fresh-events.json").read_text())
    cases={}
    with ProcessBackend(ROOT/"build") as backend:
        for name,policy,bounds in (("repaired",sample,{}),("limited",sample,dict(max_trials=8)),("missing",all_events,dict(max_restarts=0))):
            root=output/name
            baseline="fixed" if name=="missing" else "faulty"
            assert run(Campaign("gateway",baseline,**bounds),backend,context(policy),root/"before",lambda _:None)==1
            if name=="repaired":
                witness=json.loads((root/"before/witness.json").read_text())
                assert replay(witness,backend,20,root/"before",lambda _:None)==0
            code=run(Campaign("gateway","fixed",**bounds),backend,context(policy),root/"candidate",lambda _:None)
            assert code=={"repaired":0,"limited":2,"missing":1}[name]
            write_contract_review(root/"before/report.json",root/"candidate/report.json",root/"review")
            cases[name]=root/"review/index.html"
    checks=[]
    with sync_playwright() as p:
        browser=p.chromium.launch()
        try:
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
                        if stage=="repair":
                            text=page.get_by_role("heading",level=1).inner_text()
                            assert ("passes" in text)==(name=="repaired"),text
                        if stage=="replay" and name!="repaired":
                            assert "not been replayed" in page.get_by_role("heading",level=1).inner_text()
                        if stage=="failure" and name=="missing":
                            assert "required event" in page.get_by_role("heading",level=1).inner_text()
                        if (name=="repaired" and width==1440 and stage in {"failure","repair"}) or (width==390 and stage==("failure" if name=="missing" else "repair")):
                            page.screenshot(path=str(images/f"{name}-{stage}-{width}.png"),full_page=True)
                        checks.append(dict(case=name,stage=stage,width=width,passed=True))
                    page.locator('button.nav-item[data-stage="failure"]').click()
                    start=page.locator('#grant').input_value()
                    page.get_by_role("button",name="Next →",exact=True).click()
                    assert page.locator('#grant').input_value()!=start
                    page.get_by_role("button",name="Evidence & scope").click()
                    assert page.locator('#scope-panel').is_visible()
                    page.keyboard.press("Escape")
                    assert page.locator('#scope-panel').is_hidden()
                    page.locator('button.nav-item[data-stage="failure"]').focus()
                    page.keyboard.press("ArrowRight")
                    assert page.locator('button.nav-item[data-stage="search"]').get_attribute("aria-selected")=="true"
                    assert not errors,errors
                    page.close()
        finally:
            browser.close()
    summary=dict(platform="Linux browser and process execution",viewports=3,cases=3,stage_checks=len(checks),checks=checks,
                 scope="Engineering QA screenshots only. No native QNX, public availability, recordings or submission media.")
    (images/"checks.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps({key:value for key,value in summary.items() if key!="checks"}))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument("--output",type=Path,required=True)
    check(parser.parse_args().output)
