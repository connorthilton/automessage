# sender_console.py
import os
import sys
import json
import csv
import time
import asyncio
import getpass
from pathlib import Path

from playwright.async_api import async_playwright

AUDIT_SENT = "audit_sent.csv"
AUDIT_FAILED = "audit_failed.csv"
IDEMP_LOG = "sent_ids.csv"

def ensure_audit_files():
    if not Path(AUDIT_SENT).exists():
        with open(AUDIT_SENT,"w",newline="",encoding="utf-8") as f:
            csv.writer(f).writerow(["timestamp","lead_id","name","status","message"])
    if not Path(AUDIT_FAILED).exists():
        with open(AUDIT_FAILED,"w",newline="",encoding="utf-8") as f:
            csv.writer(f).writerow(["timestamp","lead_id","name","reason"])
    if not Path(IDEMP_LOG).exists():
        with open(IDEMP_LOG,"w",newline="",encoding="utf-8") as f:
            csv.writer(f).writerow(["lead_id"])

def append_sent(lead_id: str, name: str, status: str, message: str):
    with open(AUDIT_SENT,"a",newline="",encoding="utf-8") as f:
        csv.writer(f).writerow([int(time.time()), lead_id, name, status, message])

def append_failed(lead_id: str, name: str, reason: str):
    with open(AUDIT_FAILED,"a",newline="",encoding="utf-8") as f:
        csv.writer(f).writerow([int(time.time()), lead_id, name, reason])

def mark_id_sent(lead_id: str):
    with open(IDEMP_LOG,"a",newline="",encoding="utf-8") as f:
        csv.writer(f).writerow([lead_id])

def load_sent_ids() -> set:
    s=set(); p=Path(IDEMP_LOG)
    if p.exists():
        with open(p,"r",encoding="utf-8") as f:
            r=csv.reader(f); next(r,None)
            for row in r:
                if row: s.add(row[0])
    return s

async def prompt_async(msg: str) -> str:
    return await asyncio.to_thread(input, msg)

async def login_messenger(page):
    login_url = (await prompt_async("Sender: messenger login URL: ")).strip()
    username = (await prompt_async("Sender: messenger username/email: ")).strip()
    password = await asyncio.to_thread(getpass.getpass, "Sender: messenger password: ")

    print("Sender: navigating to login…")
    await page.goto(login_url)
    await page.wait_for_selector("#admin_login")
    await page.fill("#admin_login", username)
    await page.wait_for_selector("#admin_password")
    await page.fill("#admin_password", password)

    try:
        await page.wait_for_selector("iframe[title='reCAPTCHA']", timeout=3000)
        frame = page.frame_locator("iframe[title='reCAPTCHA']")
        await frame.locator(".recaptcha-checkbox-border").click()
    except Exception:
        pass
    await prompt_async("Sender: solve CAPTCHA if needed, then press Enter to continue…")

    await page.click("button:has-text('Sign In')")

async def timed_prompt(timeout=5):
    try:
        import msvcrt  # type: ignore
    except ImportError:
        s = await prompt_async("Press [Enter] to send, 'n' to skip, 'p' to pause: ")
        return s.strip().lower()
    print(f"Press [Enter] to send, 'n' to skip, 'p' to pause (auto re-fill in {timeout}s)…", end="", flush=True)
    buf=""; import time as _t
    start=_t.time()
    while _t.time()-start<timeout:
        if msvcrt.kbhit():
            ch=msvcrt.getwche()
            if ch in ("\r","\n"):
                print(); return buf.strip().lower()
            elif ch=="\b":
                if buf: buf=buf[:-1]
            else: buf+=ch
        await asyncio.sleep(0.05)
    print(); return None

async def send_one_message_ui(page, name: str, message: str) -> str:
    print(f"\nSender: processing {name}")
    await page.wait_for_selector("#search")
    await page.fill("#search", name)
    await asyncio.sleep(2)

    max_attempts, attempt, success = 3, 0, False
    while attempt < max_attempts:
        try:
            await page.click(f"button:has-text('{name}')", timeout=3000)
            success=True; break
        except Exception:
            print(f"Sender: no result for '{name}'.")
            choice=(await prompt_async("[Enter]=retry, 'n'=skip, 'q'=quit: ")).strip().lower()
            if choice=="n": return "skipped"
            elif choice=="q": raise KeyboardInterrupt()
            else: attempt+=1
    if not success: return "skipped"

    try:
        msg_box = page.locator("#newMessage")
        await msg_box.wait_for(timeout=5000)
        if not (await msg_box.is_visible()) or not (await msg_box.is_enabled()):
            raise Exception("Message box not usable")
        await asyncio.sleep(0.5)
        await msg_box.fill(message)
    except Exception:
        print("Sender: message box not usable; likely archived/opted-out.")
        choice=(await prompt_async("[Enter]=retry search, 'n'=skip, 'q'=quit: ")).strip().lower()
        if choice=="n": return "skipped"
        elif choice=="q": raise KeyboardInterrupt()
        else: return "skipped"

    first_window = await timed_prompt(timeout=5)
    if first_window is None:
        try:
            await msg_box.fill(""); await msg_box.fill(message)
            print("Sender: re-filled after idle.")
        except Exception:
            print("Sender: could not re-fill, proceeding.")

    elif first_window == "":
        try:
            await page.wait_for_selector(".send-message-button-container button:not([disabled])")
            await page.click(".send-message-button-container button:not([disabled])")
            print(f"Sender: sent to {name}.")
            return "sent"
        except Exception:
            print("Sender: send error (immediate attempt).")

    elif first_window == "n":
        await page.fill("#newMessage","")
        print(f"Sender: skipped {name}."); return "skipped"

    elif first_window == "p":
        print("Sender paused. Type 'o' then Enter to continue.")
        while True:
            cont=(await prompt_async("> ")).strip().lower()
            if cont=="o": break

    while True:
        ui=(await prompt_async("[Enter]=send, 'n'=skip, 'p'=pause: ")).strip().lower()
        if ui=="n":
            await page.fill("#newMessage",""); return "skipped"
        elif ui=="p":
            print("Sender paused. Type 'o' then Enter to continue.")
            while True:
                c=(await prompt_async("> ")).strip().lower()
                if c=="o": break
            return "skipped"
        elif ui=="":
            try:
                await page.wait_for_selector(".send-message-button-container button:not([disabled])")
                await page.click(".send-message-button-container button:not([disabled])")
                print(f"Sender: sent to {name}.")
                return "sent"
            except Exception:
                print("Sender: send error.")
                return "skipped"
        else:
            print("Sender: invalid input.")

# =========================
# TCP JSONL server with bounded queue (10)
# =========================
async def run_server(port: int):
    ensure_audit_files()
    sent_ids = load_sent_ids()

    client_writer = None  # to send credits back to main

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)
        page = await browser.new_page()
        await login_messenger(page)

        queue: asyncio.Queue = asyncio.Queue(maxsize=10)  # cap of 10 ready-to-send

        async def handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            nonlocal client_writer
            client_writer = writer
            try:
                while True:
                    line = await reader.readline()
                    if not line: break
                    data = json.loads(line.decode("utf-8").strip())

                    msg_type = data.get("type")
                    if msg_type == "item":
                        await queue.put(data)  # blocks when 10 buffered
                    elif msg_type == "fail":
                        append_failed(data["lead_id"], data.get("name",""), f"gen_error: {data.get('reason')}")
                    elif msg_type == "done":
                        await queue.put({"type":"__eof__"})
                        break
            finally:
                pass  # keep writer open until done

        server = await asyncio.start_server(handle_client, "127.0.0.1", port)
        addr = ", ".join(str(sock.getsockname()) for sock in server.sockets)
        print(f"Sender listening on {addr}")

        async def consumer():
            # Every dequeue frees a slot -> send a 'credit' back to main
            while True:
                item = await queue.get()
                if item.get("type") == "__eof__":
                    queue.task_done()
                    break

                # CREDIT: freeing one queued slot
                try:
                    if client_writer is not None:
                        client_writer.write((json.dumps({"type":"credit"})+"\n").encode("utf-8"))
                        await client_writer.drain()
                except Exception:
                    pass

                lead_id = item["lead_id"]; name = item["name"]; msg = item["message"]
                if lead_id in sent_ids:
                    print(f"Sender: skip duplicate {lead_id}")
                    queue.task_done()
                    continue
                try:
                    status = await send_one_message_ui(page, name, msg)
                    if status == "sent":
                        append_sent(lead_id, name, status, msg)
                        mark_id_sent(lead_id)
                        sent_ids.add(lead_id)
                    else:
                        append_failed(lead_id, name, f"user {status}")
                except KeyboardInterrupt:
                    print("Sender quitting on user request."); break
                except Exception as e:
                    append_failed(lead_id, name, f"send_exception: {e}")
                finally:
                    queue.task_done()

            # close writer after consuming everything
            try:
                if client_writer is not None:
                    client_writer.close()
                    await client_writer.wait_closed()
            except Exception:
                pass

        async with server:
            consumer_task = asyncio.create_task(consumer())
            await consumer_task

        await browser.close()
        print("Sender: done.")

def parse_args():
    import argparse
    ap = argparse.ArgumentParser(description="Sender console (receives messages over TCP JSONL)")
    ap.add_argument("--port", type=int, required=True)
    return ap.parse_args()

def main():
    args = parse_args()
    try:
        asyncio.run(run_server(args.port))
    except KeyboardInterrupt:
        print("\nSender interrupted.")

if __name__ == "__main__":
    main()
