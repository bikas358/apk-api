import io, os, re, shutil, subprocess, tempfile, threading, uuid, zipfile
from xml.sax.saxutils import quoteattr
from flask import Flask, request, jsonify, send_file
from werkzeug.exceptions import RequestEntityTooLarge

SDK = os.environ.get("ANDROID_HOME", "/opt/sdk")
BT = SDK + "/build-tools/35.0.0"
JAR = SDK + "/platforms/android-35/android.jar"
DEX = "/opt/apk/classes.dex"
KEYSTORE = "/opt/apk/key.jks"
API_KEY = os.environ.get("API_KEY", "")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 17 * 1024 * 1024
lock = threading.Lock()


class Bad(Exception):
    pass


def fail(msg, code):
    return jsonify(error=msg), code


def run(*cmd):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if p.returncode != 0:
        app.logger.error("%s\n%s", cmd[0], p.stderr)
        raise RuntimeError(os.path.basename(cmd[0]) + " failed")


def write_site(name, data, assets):
    if not name.lower().endswith(".zip"):
        with open(os.path.join(assets, "index.html"), "wb") as f:
            f.write(data)
        return
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Bad("ZIP ফাইলটি নষ্ট।")
    files = [i for i in z.infolist()
             if not i.is_dir() and not i.filename.startswith("__MACOSX/")]
    if len(files) > 2000 or sum(i.file_size for i in files) > 60 * 1024 * 1024:
        raise Bad("ZIP এর ভেতরের ফাইল অনেক বড় বা অনেক বেশি।")
    indexes = sorted((i.filename for i in files
                      if i.filename.split("/")[-1].lower() == "index.html"),
                     key=lambda n: n.count("/"))
    if not indexes:
        raise Bad("ZIP এর ভেতরে index.html নেই।")
    root = indexes[0][:-len("index.html")]
    base = os.path.realpath(assets)
    for i in files:
        if not i.filename.startswith(root):
            continue
        rel = i.filename[len(root):]
        if rel.lower() == "index.html":
            rel = "index.html"
        dest = os.path.realpath(os.path.join(base, rel))
        if not dest.startswith(base + os.sep):
            raise Bad("ZIP এ অনিরাপদ ফাইল পাথ আছে।")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with z.open(i) as src, open(dest, "wb") as out:
            shutil.copyfileobj(src, out)


def manifest(label):
    if label[:1] in ("@", "?"):
        label = "\\" + label
    pkg = "com.webapp.a" + uuid.uuid4().hex[:12]
    return f"""<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="{pkg}" android:versionCode="1" android:versionName="1.0">
  <uses-permission android:name="android.permission.INTERNET"/>
  <application android:label={quoteattr(label)} android:icon="@drawable/icon"
      android:usesCleartextTraffic="true"
      android:theme="@android:style/Theme.DeviceDefault.Light.NoActionBar">
    <activity android:name="app.web.MainActivity" android:exported="true"
        android:configChanges="orientation|screenSize|keyboardHidden">
      <intent-filter>
        <action android:name="android.intent.action.MAIN"/>
        <category android:name="android.intent.category.LAUNCHER"/>
      </intent-filter>
    </activity>
  </application>
</manifest>"""


def build(work, label, html_name, html, icon):
    if icon.startswith(b"\x89PNG\r\n\x1a\n"):
        ext = "png"
    elif icon.startswith(b"\xff\xd8\xff"):
        ext = "jpg"
    else:
        raise Bad("আইকন অবশ্যই PNG বা JPEG হতে হবে।")
    res, assets = work + "/res", work + "/assets"
    os.makedirs(res + "/drawable")
    os.makedirs(assets)
    with open(f"{res}/drawable/icon.{ext}", "wb") as f:
        f.write(icon)
    write_site(html_name, html, assets)
    with open(work + "/AndroidManifest.xml", "w", encoding="utf-8") as f:
        f.write(manifest(label))
    run(BT + "/aapt2", "compile", "--dir", res, "-o", work + "/res.zip")
    run(BT + "/aapt2", "link", "-I", JAR, "--manifest", work + "/AndroidManifest.xml",
        "-A", assets, "--min-sdk-version", "23", "--target-sdk-version", "35",
        "-o", work + "/base.apk", work + "/res.zip")
    with zipfile.ZipFile(work + "/base.apk", "a", zipfile.ZIP_DEFLATED) as z:
        z.write(DEX, "classes.dex")
    run(BT + "/zipalign", "-f", "4", work + "/base.apk", work + "/aligned.apk")
    run(BT + "/apksigner", "sign", "--ks", KEYSTORE, "--ks-pass", "pass:android",
        "--min-sdk-version", "23", "--out", work + "/app.apk", work + "/aligned.apk")
    with open(work + "/app.apk", "rb") as f:
        return f.read()


@app.get("/")
def health():
    return jsonify(ok=True)


@app.errorhandler(RequestEntityTooLarge)
def too_large(e):
    return fail("ফাইল অনেক বড়।", 413)


@app.post("/api/v1/build")
def api_build():
    if API_KEY and request.args.get("key") != API_KEY:
        return fail("API key ভুল।", 401)
    label = (request.form.get("app_name") or "").strip()
    html = request.files.get("html")
    icon = request.files.get("icon")
    if not label or len(label) > 80 or not label.isprintable() or not html or not icon:
        return fail("app_name, html এবং icon ঠিকভাবে দিন।", 400)
    if not lock.acquire(timeout=30):
        return fail("সার্ভার ব্যস্ত। একটু পরে চেষ্টা করুন।", 429)
    try:
        with tempfile.TemporaryDirectory() as work:
            apk = build(work, label, html.filename or "index.html",
                        html.read(), icon.read())
    except Bad as e:
        return fail(str(e), 400)
    except Exception:
        app.logger.exception("build failed")
        return fail("বিল্ড ব্যর্থ হয়েছে। লোগো ও ফাইল ঠিক আছে কিনা দেখুন।", 500)
    finally:
        lock.release()
    resp = send_file(io.BytesIO(apk), mimetype="application/vnd.android.package-archive")
    safe = re.sub(r"[^A-Za-z0-9 _-]", "", label).strip()
    if label.isascii() and safe:
        resp.headers["Content-Disposition"] = f'attachment; filename="{safe}.apk"'
    return resp
