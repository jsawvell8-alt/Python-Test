from flask import Flask, render_template_string, request, send_from_directory
import os
from PIL import Image
from pyzbar.pyzbar import decode
import requests
import webbrowser

app = Flask(__name__)

@app.route('/att_logo')
def att_logo():
    return send_from_directory("logo", "att.png")

HEADER_HTML = """
<div class="header">
  <div class="header-left">
    <img src="/att_logo" alt="AT&T Logo">
    <span>QR Code URL Checker</span>
  </div>
</div>
"""

BASE_STYLE = """
<style>
  body { background-color: #009FDB; font-family: Arial, sans-serif; color: #fff; }
  .header { display: flex; align-items: center; justify-content: flex-start; background-color: #fff; padding: 16px 24px; margin-bottom: 24px; border-radius: 0 0 12px 12px;}
  .header-left { display: flex; align-items: center; }
  .header img { height: 48px; margin-right: 18px; background: #fff; border-radius: 50%; padding: 4px; }
  .header span { font-size: 1.5em; font-weight: bold; letter-spacing: 1px; color: #009FDB; }
  .cta-btn {
    background-color: #0072CE;
    color: #fff;
    border: none;
    padding: 8px 24px;
    border-radius: 6px;
    font-weight: bold;
    cursor: pointer;
    margin-top: 12px;
    margin-left: 12px;
    font-size: 1em;
    display: inline-block;
    vertical-align: middle;
  }
  label { color: #fff; font-weight: bold; }
  input[type="text"] { width: 350px; padding: 4px; border-radius: 4px; border: none; margin-bottom: 8px; }
  pre { background: #fff; color: #0072CE; padding: 12px; border-radius: 8px; font-size: 1em; margin-top: 24px; overflow-x: auto; }
  .instructions { margin-bottom: 18px; }
  .form-row {
    display: flex;
    align-items: center;
    gap: 0;
  }
</style>
"""

QR_HTML = """
<!doctype html>
<html>
<head>
<title>QR Code URL Checker</title>
{{ BASE_STYLE|safe }}
</head>
<body>
  {{ HEADER_HTML|safe }}
  <div class="instructions">
    <b>Instructions:</b><br>
    Enter the full path to the folder containing your QR code images (.png, .jpg, .jpeg).<br>
    The app will scan each image for a QR code, extract the URL, and check if the URL is reachable.<br>
    <br>
    All fields are required.
  </div>
  <form method=post>
    <label>QR Image Folder Path: <input type="text" name="folder_path" value="{{ folder_path }}"></label><br>
    <div class="form-row">
      <input type=submit value="Check QR Codes" class="cta-btn">
    </div>
  </form>
  <pre>{{ output }}</pre>
</body>
</html>
"""

def check_qr_urls_in_folder(folder_path):
    results = []
    urls_to_open = []
    for filename in os.listdir(folder_path):
        if filename.lower().endswith(('.png', '.jpg', '.jpeg')):
            img_path = os.path.join(folder_path, filename)
            try:
                img = Image.open(img_path)
                decoded_objs = decode(img)
                if not decoded_objs:
                    results.append((filename, "No QR code found", ""))
                for obj in decoded_objs:
                    url = obj.data.decode('utf-8')
                    urls_to_open.append(url)
                    try:
                        response = requests.head(url, allow_redirects=True, timeout=10)
                        status = response.status_code
                    except Exception as e:
                        status = f"Error: {e}"
                    results.append((filename, url, status))
            except Exception as e:
                results.append((filename, "Error decoding image", f"Error: {e}"))
    # Open each URL in the default browser
    for url in urls_to_open:
        webbrowser.open_new_tab(url)
    return results

@app.route("/", methods=["GET", "POST"])
def qr_checker():
    output = ""
    folder_path = request.form.get("folder_path", "")
    if request.method == "POST" and folder_path:
        if not os.path.isdir(folder_path):
            output = f"Folder not found: {folder_path}"
        else:
            results = check_qr_urls_in_folder(folder_path)
            if results:
                output = "\n".join(f"{fname}: {url} --> {status}" for fname, url, status in results)
            else:
                output = "No QR codes found in images."
    return render_template_string(
        QR_HTML,
        folder_path=folder_path,
        output=output,
        BASE_STYLE=BASE_STYLE,
        HEADER_HTML=HEADER_HTML
    )

if __name__ == "__main__":
    app.run(debug=True)