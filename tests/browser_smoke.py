"""Optional end-to-end browser check. Requires Playwright and Chromium.

Run: python tests/browser_smoke.py
Uses a temporary database and starts/stops its own server.
"""
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]

def main():
    with tempfile.TemporaryDirectory() as work:
        env={**os.environ,"ENQUIRY_DB":str(Path(work)/"browser.db"),"ENQUIRY_LLM_URL":"","ENQUIRY_LLM_MODEL":"",
             "ENQUIRY_GMAIL_USER":"operator@example.test","ENQUIRY_GMAIL_CLIENT":str(Path(work)/"missing.json"),"ENQUIRY_IMAP_HOST":""}
        subprocess.run([sys.executable,"-m","app.seed"],cwd=ROOT,env=env,check=True)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        url=f"http://127.0.0.1:{port}"
        with open(Path(work)/"server.log","w") as logs:
            server=subprocess.Popen([sys.executable,"-m","uvicorn","app.main:app","--host","127.0.0.1","--port",str(port)],cwd=ROOT,env=env,stdout=logs,stderr=logs)
            try:
                for _ in range(80):
                    try:
                        with urlopen(url+"/api/health",timeout=0.5): break
                    except OSError: time.sleep(.1)
                else: raise RuntimeError("Server failed to start")
                with sync_playwright() as p:
                    binary=os.getenv("CHROMIUM_PATH") or shutil.which("chromium")
                    options=[{"executable_path":binary,"args":["--no-sandbox"]}] if binary else []
                    options += [{"channel":"msedge"},{"channel":"chrome"},{}]
                    browser=None
                    for option in options:
                        try:
                            browser=p.chromium.launch(headless=True,**option);break
                        except Exception: continue
                    if browser is None:
                        raise RuntimeError("No usable Chrome/Edge/Chromium; run python -m playwright install chromium.")
                    page=browser.new_page(viewport={"width":1440,"height":1000})
                    errors=[]
                    page.on("pageerror",lambda err:errors.append(str(err)))
                    page.goto(url)
                    expect(page.locator("#total")).to_have_text("6")
                    expect(page.locator("#detail h2")).to_have_text("Sparks from appliance")
                    page.locator("#draft").fill("Keep my unsaved reply")
                    page.locator("[data-ticket='in_progress']").click()
                    expect(page.locator(".ticket .badge")).to_have_text("In progress")
                    expect(page.locator("#draft")).to_have_value("Keep my unsaved reply")
                    page.route("**/ticket",lambda route:route.fulfill(status=409,json={"detail":"Ticket conflict"}),times=1)
                    page.locator("[data-ticket='resolved']").click()
                    expect(page.locator("#notice")).to_contain_text("Ticket conflict")
                    expect(page.locator("#draft")).to_be_editable()
                    expect(page.locator("#draft")).to_have_value("Keep my unsaved reply")
                    page.get_by_role("button",name="Dismiss notification").click()
                    expect(page.locator("#notice")).not_to_be_visible()
                    page.locator("#search").fill("absentxxxxxxxx")
                    expect(page.locator("#draft")).to_have_count(0)
                    expect(page.locator(".empty-small")).to_contain_text("No matching enquiries")
                    page.locator("#search").fill("")
                    expect(page.locator("#draft")).to_have_value("Keep my unsaved reply")
                    page.get_by_role("button",name="New enquiry").click()
                    page.get_by_role("button",name="Pricing",exact=True).click()
                    page.get_by_role("button",name="Classify enquiry").click()
                    expect(page.locator("#total")).to_have_text("7")
                    expect(page.locator("#detail h2")).to_have_text("Repair estimate")
                    expect(page.locator(".detail-top .badge")).to_have_text("Ready for approval")
                    page.get_by_role("textbox",name="Response draft").fill("Reviewed pricing response.")
                    page.get_by_role("button",name="Approve draft").click()
                    expect(page.locator(".detail-top .badge")).to_have_text("Approved")
                    expect(page.locator("#approved")).to_have_text("1")
                    page.locator("nav").get_by_role("button",name="Needs attention").click()
                    expect(page.locator("#filter-title")).to_have_text("Needs attention")
                    page.get_by_role("button",name="All enquiries").click()
                    page.locator("#search").fill("invoice")
                    expect(page.locator(".enquiry-item")).to_have_count(1)
                    page.locator(".enquiry-item").click()
                    expect(page.locator("#detail h2")).to_have_text("Request for refund")
                    page.locator("#search").fill("")
                    page.get_by_role("button",name="New enquiry").click()
                    page.get_by_role("button",name="Safety",exact=True).click()
                    page.get_by_role("button",name="Classify enquiry").click()
                    expect(page.locator(".detail-top .badge")).to_have_text("Needs attention")
                    expect(page.locator(".decision-grid .badge")).to_have_text("urgent")
                    page.get_by_role("button",name="New enquiry").click()
                    page.get_by_label("Customer name").fill("XSS check")
                    page.get_by_label("Email").fill("xss@example.test")
                    page.get_by_label("Subject").fill("Browser input escape")
                    page.get_by_label("Message",exact=True).fill("<img src=x onerror=alert(1)>")
                    page.get_by_role("button",name="Classify enquiry").click()
                    expect(page.locator(".message")).to_have_text("<img src=x onerror=alert(1)>")
                    expect(page.locator(".message img")).to_have_count(0)
                    page.reload()
                    expect(page.locator("#total")).to_have_text("9")
                    page.locator("#import-file").set_input_files(ROOT/"examples/emails/repair_estimate.eml")
                    expect(page.locator("#total")).to_have_text("10")
                    expect(page.locator("#detail h2")).to_have_text("Repair estimate")
                    expect(page.locator(".meta")).to_contain_text("Email file")
                    page.locator("#import-file").set_input_files(ROOT/"examples/emails/repair_estimate.eml")
                    expect(page.locator("#notice")).to_contain_text("already imported")
                    expect(page.locator("#total")).to_have_text("10")
                    page.get_by_text("Correct classification",exact=True).click()
                    page.locator("#correct-form select").select_option("billing")
                    page.get_by_label("Reason for correction").fill("Customer clarified this is a payment discrepancy.")
                    page.once("dialog",lambda d:d.accept())
                    page.get_by_role("button",name="Apply correction & regenerate draft").click()
                    expect(page.locator(".detail-top .badge")).to_have_text("Needs attention")
                    expect(page.locator(".decision-head .badge")).to_have_text("Operator corrected")
                    page.once("dialog",lambda d:d.accept())
                    page.get_by_role("button",name="Approve draft").click()
                    expect(page.locator(".detail-top .badge")).to_have_text("Approved")
                    with page.expect_download() as download:
                        page.get_by_role("link",name="Export .eml").click()
                    assert download.value.suggested_filename.endswith(".eml")
                    page.get_by_role("button",name="Evaluation",exact=True).click()
                    expect(page.locator("#evaluation-body")).to_contain_text("Intent accuracy")
                    page.get_by_role("button",name="Done",exact=True).click()
                    page.locator("[data-ticket='in_progress']").click()
                    expect(page.locator(".ticket .badge")).to_have_text("In progress")
                    page.once("dialog",lambda d:d.accept())
                    page.locator("[data-ticket='responded']").click()
                    expect(page.locator("#deadline")).to_contain_text("Reply recorded")
                    page.locator("[data-ticket='resolved']").click()
                    expect(page.locator(".ticket .badge")).to_have_text("Resolved")
                    page.locator("#analytics").click()
                    expect(page.locator("#op-body")).to_contain_text("1 recorded reply")
                    page.locator("#op-close").click()
                    page.locator("#settings").click()
                    page.locator("[name='business']").fill("Demo workshop")
                    page.locator("#settings-form button").click()
                    expect(page.locator(".workspace strong")).to_have_text("Demo workshop")
                    # Emulate only the native picker and Google navigation in this browser check.
                    gmail_state=dict(configured=False,connected=False,account="")
                    def configure_gmail(route):
                        assert route.request.post_data_json=={"account":"agent@example.test"}
                        gmail_state.update(configured=True,account="agent@example.test")
                        route.fulfill(json=gmail_state)
                    page.route("**/api/gmail/setup",configure_gmail)
                    page.locator("#gmail").click()
                    expect(page.locator("#op-title")).to_have_text("Gmail")
                    expect(page.locator("#gmail-setup")).to_be_visible()
                    expect(page.locator("#op-body")).not_to_contain_text("Configured by the server environment")
                    page.route("**/api/gmail/status",lambda route:route.fulfill(json=gmail_state))
                    page.get_by_label("Gmail address").fill("agent@example.test")
                    page.get_by_role("button",name="Choose JSON and save").click()
                    expect(page.locator("#connect")).to_be_visible()
                    expect(page.locator("#op-body")).to_contain_text("agent@example.test")
                    page.route("**/api/gmail/connect",lambda route:route.fulfill(json={"url":url+"/?gmail=connected"}))
                    gmail_state["connected"]=True
                    page.locator("#connect").click()
                    expect(page.locator("#notice")).to_contain_text("Gmail connected")
                    expect(page.locator("#gmail-tools")).to_be_visible()
                    page.locator("#gmail").click()
                    page.route("**/api/gmail/disconnect",lambda route:route.fulfill(json={"connected":False}))
                    page.locator("#disconnect").click()
                    expect(page.locator("#gmail-tools")).to_be_hidden()
                    page.locator("#import-file").set_input_files(ROOT/"examples/emails/repair_followup.eml")
                    expect(page.locator("#total")).to_have_text("11")
                    page.get_by_text("Conversation · 2 messages").click()
                    expect(page.locator(".reference article")).to_have_count(2)
                    expect(page.locator("#draft")).to_have_value(re.compile("Demo workshop Support"))
                    if os.getenv("SCREENSHOT_PATH"):
                        page.locator("#search").fill("Repair estimate")
                        page.locator(".enquiry-item").first.click()
                        expect(page.locator("#detail h2")).to_have_text("Repair estimate")
                        page.locator("#search").fill("")
                        page.screenshot(path=os.environ["SCREENSHOT_PATH"],full_page=True)
                    phone=browser.new_page(viewport={"width":390,"height":844},is_mobile=True,device_scale_factor=1,has_touch=True)
                    phone.goto(url)
                    expect(phone.locator("#total")).to_have_text("11")
                    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "Mobile layout overflows horizontally"
                    phone.get_by_role("button",name="New enquiry").click()
                    expect(phone.locator("#new-dialog")).to_be_visible()
                    phone.get_by_role("button",name="Cancel",exact=True).click()
                    expect(phone.locator("#new-dialog")).not_to_be_visible()
                    phone.locator("#new-button").click()
                    phone.locator("[data-sample='pricing']").click()
                    phone.locator("#new-form [name='subject']").fill("Urgent TV repair")
                    phone.locator("#new-form [name='message']").fill(
                        "The TV has a black screen. What is the earliest appointment and what are the estimated charges?")
                    phone.locator("#submit-button").click()
                    expect(phone.locator("#detail h2")).to_have_text("Urgent TV repair")
                    expect(phone.locator(".decision .tags")).to_contain_text("Pricing")
                    expect(phone.locator("#draft")).to_have_value(re.compile("earliest"))
                    expect(phone.locator("#draft")).to_have_value(re.compile("estimate"))
                    phone.locator("#search").fill("pricing")
                    expect(phone.locator(".enquiry-item.selected")).to_contain_text("Urgent TV repair")
                    phone.locator("#search").fill("")
                    for width in (320,390,768,1024,1440):
                        phone.set_viewport_size({"width":width,"height":844})
                        for button,content in (("#analytics",".eval-grid"),("#settings","#settings-form")):
                            phone.locator(button).click()
                            expect(phone.locator(content)).to_be_visible()
                            assert phone.evaluate("""Array.from(document.querySelectorAll(
                              'html,.desk,.detail,.decision,.sidebar,dialog[open],.targets,.eval-grid,.tools'
                            )).every(el=>el.scrollWidth<=el.clientWidth+1)"""), (width,button)
                            if button=="#settings":
                                expect(phone.locator("#settings-form button")).to_be_in_viewport()
                            phone.locator("#op-close").click()
                    assert phone.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                    # Intercept Gmail entirely. No test can contact a mailbox.
                    mocked=browser.new_page()
                    mocked.on("pageerror",lambda err:errors.append(str(err)))
                    mocked.clock.install()
                    checks=[]
                    writes=[]
                    sample=page.evaluate("records[0]")
                    latest="The fridge still needs repair.\nPlease help today."
                    quoted="\r\n\r\nOn Thu, 17 Dec 2026 at 19:31, <agent@example.test> wrote:\r\n\r\n> Hello,\r\n>\r\n> Which appliance?\r\n>"
                    sample.update(channel="gmail",gmail_id="m1",gmail_account="agent@example.test",
                                  message=latest+quoted)
                    sample["history"]=[dict(sample,id="prior",message="My fridge is warm."),dict(sample)]
                    def fake_sync(route):
                        checks.append(1)
                        route.fulfill(json=dict(imported=0,duplicates=1,rejected=0,skipped=0))
                    def fake_write(route):
                        writes.append(route.request.post_data_json)
                        route.fulfill(json={"ok":True})
                    mocked.route("**/api/gmail/status",lambda route: route.fulfill(json={"connected":True}))
                    mocked.route("**/api/gmail/sync",fake_sync)
                    mocked.route("**/api/enquiries",lambda route: route.fulfill(json=[sample]))
                    mocked.route("**/api/enquiries/"+sample["id"],lambda route: route.fulfill(json=sample))
                    mocked.route("**/gmail-reply",fake_write)
                    mocked.goto(url)
                    expect(mocked.locator("#detail .message")).to_have_text(latest)
                    expect(mocked.locator(".preview")).to_have_text(latest)
                    history=mocked.locator("details.reference").first
                    history.locator("summary").click()
                    expect(history).to_contain_text("My fridge is warm.")
                    expect(history).to_contain_text("Which appliance?")
                    history.locator("summary").click()
                    for body,expected in [(latest+quoted.replace(", <",",\n<"),latest),
                                          (quoted,quoted),(latest+quoted+"\nMy answer",latest+quoted+"\nMy answer")]:
                        assert mocked.evaluate("message => customerMessage({channel:'gmail',message})",body)==expected
                    mocked.locator("#draft").fill("Final text")
                    mocked.once("dialog",lambda d:d.accept())
                    mocked.locator("#auto-sync").check()
                    expect(mocked.locator("#sync-status")).to_contain_text("1 duplicate")
                    mocked.clock.fast_forward(61000)
                    expect(mocked.locator("#sync-status")).to_contain_text("1 duplicate")
                    assert len(checks)==2 and not writes
                    expect(mocked.locator("#draft")).to_have_value("Final text")
                    mocked.route("**/api/gmail/sync",lambda route:route.fulfill(status=502,json={"detail":"Mailbox offline"}),times=1)
                    mocked.clock.fast_forward(61000)
                    expect(mocked.locator("#auto-sync")).not_to_be_checked()
                    expect(mocked.locator("#notice")).to_contain_text("Sync paused")
                    expect(mocked.locator("#draft")).to_have_value("Final text")
                    mocked.locator("#notice button").click()
                    mocked.locator("#gmail-send").click()
                    expect(mocked.locator(".reply-preview")).to_have_text("Final text")
                    expect(mocked.locator("#op-body")).to_contain_text(sample["email"])
                    mocked.set_viewport_size({"width":390,"height":844})
                    assert mocked.locator("#operations").evaluate("el => el.scrollWidth <= el.clientWidth")
                    mocked.locator("#cancel-reply").click()
                    assert not writes
                    mocked.locator("#gmail-draft").click()
                    mocked.locator("#confirm-reply").click()
                    expect(mocked.locator("#notice")).to_contain_text("Draft saved")
                    expect(mocked.locator("#gmail-send")).to_be_enabled()
                    mocked.locator("#gmail-send").click()
                    mocked.locator("#confirm-reply").click()
                    expect(mocked.locator("#notice")).to_contain_text("Gmail accepted")
                    assert [w["confirmation"] for w in writes]==["save_draft","send_now"]
                    assert not errors,errors
                    browser.close()
                print("Browser smoke passed: create, approve, filter, search, safety escalation, email import/deduplication, operator correction, reply export, evaluation, HTML escaping, reload and mobile layout.")
            finally:
                server.terminate()
                server.wait(timeout=10)

if __name__=="__main__":main()
