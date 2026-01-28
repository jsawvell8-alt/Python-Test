import os, re, unicodedata, urllib.parse
from html import unescape
from email import policy
from email.parser import BytesParser
from flask import Flask, render_template_string, request, abort, url_for
from bs4 import BeautifulSoup
import requests
from urllib.parse import unquote
from markupsafe import Markup, escape

# --- CONFIG ---
EML_FOLDER = '/Users/jq7344/Documents/Email_Examples'
LINK_TIMEOUT = 8
MAX_LINKS = 50
PREVIEW_MARKER = "<!--PREVIEW_TEXT_SNIPPET_STARTS_ON_NEXT_LINE-->"
PARSER = "html.parser"

app = Flask(__name__)

# --- SUBJECT FILTER (bold only payload after last ] if no UV16 block) ---
@app.template_filter('bold_after_uv16')
def bold_after_uv16(subject):
    uv_match = re.search(r'(UV16:.*?\])', subject)
    if uv_match:
        before = subject[:uv_match.end()]
        after = subject[uv_match.end():]
        return Markup(f"{escape(before)}<strong>{escape(after)}</strong>")
    last_bracket = subject.rfind(']')
    if last_bracket != -1 and last_bracket < len(subject) - 1:
        before = subject[:last_bracket + 1]
        after = subject[last_bracket + 1:]
        return Markup(f"{escape(before)}<strong>{escape(after)}</strong>")
    return Markup(f"<strong>{escape(subject)}</strong>")

# --- HELPERS ---
def safe_filename(name):
    if '/' in name or '..' in name or name.startswith('.'):
        abort(400)
    return name

def parse_eml(path):
    with open(path, 'rb') as f:
        return BytesParser(policy=policy.default).parse(f)

def extract_html_from_eml(eml_path):
    msg = parse_eml(eml_path)
    if not msg.is_multipart():
        return msg.get_content() if msg.get_content_type() == 'text/html' else None
    html_parts = []
    for part in msg.walk():
        if part.get_content_type() == 'text/html':
            try:
                html_parts.append(part.get_content())
            except Exception:
                pass
    return max(html_parts, key=lambda h: len(h)) if html_parts else None

def get_eml_subject(eml_path):
    try:
        msg = parse_eml(eml_path)
        subj = msg.get('subject')
        return subj if subj else os.path.basename(eml_path)
    except Exception:
        return os.path.basename(eml_path)

def extract_preview_text(eml_path):
    html = extract_html_from_eml(eml_path)
    if not html:
        return ""
    lines = html.splitlines()
    for i, line in enumerate(lines):
        if PREVIEW_MARKER in line:
            for nxt in lines[i+1:]:
                txt = nxt.strip()
                if txt:
                    txt = re.sub(r'<[^>]+>', '', txt)
                    return unescape(txt.strip())
    # fallback: first non-empty stripped text line
    for line in lines:
        txt = re.sub(r'<[^>]+>', '', line).strip()
        if txt:
            return unescape(txt)
    return ""

def extract_alt_texts(html_content, dedupe=True, normalize=True, skip_hidden=True):
    if not html_content:
        return []
    try:
        soup = BeautifulSoup(html_content, PARSER)
    except Exception:
        soup = BeautifulSoup(html_content, 'html.parser')

    def is_hidden(img):
        if not skip_hidden:
            return False
        style = (img.get('style') or '').lower()
        if 'display:none' in style or 'mso-hide:all' in style or 'visibility:hidden' in style:
            return True
        if re.search(r'width:\s*0', style) or re.search(r'height:\s*0', style):
            return True
        return False

    seen = set()
    out = []
    for img in soup.find_all('img'):
        if is_hidden(img):
            continue
        alt = img.get('alt')
        if alt is None:
            continue
        alt_clean = unescape(alt)
        alt_clean = unicodedata.normalize('NFKC', alt_clean)
        alt_clean = alt_clean.replace('\u00a0', ' ')
        alt_clean = re.sub(r'[\u200B-\u200F\u202A-\u202E\u2060]', '', alt_clean)
        alt_clean = re.sub(r'[‐‑–—]', '-', alt_clean)
        alt_clean = re.sub(r'\s+', ' ', alt_clean).strip()
        if not alt_clean:
            continue
        key = alt_clean.lower() if normalize else alt_clean
        if not dedupe or key not in seen:
            seen.add(key)
            out.append(alt_clean)
    return out

def extract_proofpoint_url(url):
    match = re.search(r'__([^;]+);', url)
    if match:
        real_url = match.group(1).strip('_')
        return urllib.parse.unquote(real_url)
    match = re.search(r'__([^_]+)__', url)
    if match:
        return urllib.parse.unquote(match.group(1))
    return url

def get_links_and_redirects(html_content):
    soup = BeautifulSoup(html_content, 'html.parser')
    anchors = soup.find_all('a', href=True)[:MAX_LINKS]
    results = {}
    for a in anchors:
        raw = a['href']
        text = a.get_text(strip=True)
        if 'urldefense' in raw or 'proofpoint' in raw:
            intermediate = extract_proofpoint_url(raw)
        else:
            intermediate = raw
        try:
            resp = requests.head(intermediate, allow_redirects=True, timeout=LINK_TIMEOUT)
            final_url = resp.url
        except Exception:
            final_url = intermediate
        results[raw] = {'text': text, 'final': final_url}
    return results

# --- HTML TEMPLATE ---
HTML_TEMPLATE = """
<!doctype html>
<title>Email Proof Tool</title>
<style>
 body { background:#00A8E0; font-family:Arial,sans-serif; color:#fff; }
 .container { background:rgba(255,255,255,0.95); color:#222; max-width:1000px; margin:40px auto; padding:30px; border:5px solid #000; border-radius:12px; }
 h1 { text-align:center; margin-bottom:20px; }
 label[for="eml_file"] { font-weight:bold; display:block; margin-bottom:10px; }
 select[name="eml_file"] { width:100%; min-width:300px; }
 input[type="submit"] { background:#00A8E0; color:#fff; border:none; border-radius:6px; padding:8px 24px; margin-top:10px; cursor:pointer; }
 input[type="submit"]:hover { background:#0072ce; }
 .subject-list { margin:25px 0 30px; padding-left:22px; }
 .subject-list li { margin-bottom:6px; }
 .section { background:#f8f9fa; border:1px solid #d1d5da; border-radius:6px; padding:12px 14px; margin-bottom:18px; }
 .preview { background:#e9ecef; }
 .alt { background:#fffbe6; }
 .placeholder { font-style:italic; color:#666; }
 iframe { border:none; border-radius:6px; box-shadow:0 2px 6px rgba(0,0,0,.2); background:#fff; }
 .disclaimer { font-size:8px; text-align:center; margin-top:25px; color:#444; }
</style>
<div class="container">
  <h1>Email Proof Tool</h1>
  <form method="post">
    <label for="eml_file">Select an email:</label>
    <select name="eml_file">
      {% for f in eml_files %}
        <option value="{{ f.filename }}" {% if f.filename == selected_file %}selected{% endif %}>{{ f.subject }}</option>
      {% endfor %}
    </select>
    <label style="margin-top:8px; display:block;">
      <input type="checkbox" name="resolve_links" {% if request.form.get('resolve_links') %}checked{% endif %}> Resolve links (slower)
    </label>
    <input type="submit" value="Open">
  </form>

  <ul class="subject-list">
    {% for f in subject_list %}
      <li>{{ f.subject|bold_after_uv16|safe }} [<a href="{{ url_for('preview', filename=f.filename|urlencode) }}" target="_blank">Preview</a>]</li>
    {% endfor %}
  </ul>

  <div class="section preview">
    <strong>Preview Text:</strong><br>
    {% if selected_file and preview_text %}{{ preview_text }}
    {% elif selected_file %}<span class="placeholder">No preview text found.</span>
    {% else %}<span class="placeholder">No email selected.</span>{% endif %}
  </div>

  <div class="section alt">
    <strong>Alt Text Review:</strong>
    {% if selected_file and alt_texts %}
      <ul>{% for a in alt_texts %}<li>{{ a }}</li>{% endfor %}</ul>
    {% elif selected_file %}<span class="placeholder">No alt text found.</span>
    {% else %}<span class="placeholder">No email selected.</span>{% endif %}
  </div>

  <div class="section">
    <strong>Desktop HTML Proof:</strong><br>
    {% if selected_file and html_content %}
      <iframe width="800" height="600" src="/preview/{{ selected_file|urlencode }}"></iframe>
    {% elif selected_file %}<span class="placeholder">No HTML content.</span>
    {% else %}<span class="placeholder">No email selected.</span>{% endif %}
  </div>

  <div class="section">
    <strong>Mobile HTML Proof (375px):</strong><br>
    {% if selected_file and html_content %}
      <iframe width="400" height="800" src="/preview_mobile/{{ selected_file|urlencode }}"></iframe>
    {% elif selected_file %}<span class="placeholder">No HTML content.</span>
    {% else %}<span class="placeholder">No email selected.</span>{% endif %}
  </div>

  <div class="section">
    <strong>Links and Final Destinations:</strong>
    {% if selected_file and links %}
      <ul>
      {% for raw, info in links.items() %}
        <li>
          <strong>Text:</strong> {{ info.text if info.text else 'N/A' }}<br>
          <strong>Original:</strong> <a href="{{ raw }}" target="_blank">{{ raw }}</a><br>
          <strong>Final:</strong> <a href="{{ info.final }}" target="_blank">{{ info.final }}</a>
        </li>
      {% endfor %}
      </ul>
    {% elif selected_file %}<span class="placeholder">Links not resolved (check box & reopen).</span>
    {% else %}<span class="placeholder">No email selected.</span>{% endif %}
  </div>

  <div class="disclaimer">Email Proof Tool &copy; 2025</div>
</div>
"""

# --- ROUTES ---
@app.route('/', methods=['GET', 'POST'])
def index():
    try:
        files = [f for f in os.listdir(EML_FOLDER) if f.lower().endswith('.eml')]
    except FileNotFoundError:
        files = []
    eml_items = [{'filename': f, 'subject': get_eml_subject(os.path.join(EML_FOLDER, f))} for f in files]

    selected_file = None
    html_content = None
    preview_text = ""
    alt_texts = []
    links = {}
    subject_list = eml_items

    if request.method == 'POST':
        selected_file = safe_filename(unquote(request.form['eml_file']))
        eml_path = os.path.join(EML_FOLDER, selected_file)
        if os.path.isfile(eml_path):
            html_content = extract_html_from_eml(eml_path)
            preview_text = extract_preview_text(eml_path)
            alt_texts = extract_alt_texts(html_content) if html_content else []
            if request.form.get('resolve_links') and html_content:
                links = get_links_and_redirects(html_content)
            subject_list = [x for x in eml_items if x['filename'] == selected_file]

    return render_template_string(
        HTML_TEMPLATE,
        eml_files=eml_items,
        subject_list=subject_list,
        selected_file=selected_file,
        html_content=html_content,
        preview_text=preview_text,
        alt_texts=alt_texts,
        links=links
    )

@app.route('/preview/<path:filename>')
def preview(filename):
    filename = safe_filename(unquote(filename))
    eml_path = os.path.join(EML_FOLDER, filename)
    if not os.path.isfile(eml_path):
        abort(404)
    html = extract_html_from_eml(eml_path)
    return html if html else "<p>No HTML content found.</p>"

@app.route('/preview_mobile/<path:filename>')
def preview_mobile(filename):
    filename = safe_filename(unquote(filename))
    eml_path = os.path.join(EML_FOLDER, filename)
    if not os.path.isfile(eml_path):
        abort(404)
    html = extract_html_from_eml(eml_path)
    if not html:
        return "<p>No HTML content found.</p>"
    if "<meta name=\"viewport\"" not in html.lower():
        inject = '<meta name="viewport" content="width=device-width,initial-scale=1">'
        if "<head" in html.lower():
            html = re.sub(r'(?i)<head([^>]*)>', r'<head\1>' + inject, html, count=1)
        else:
            html = inject + html
    return f'<div style="margin:0 auto; max-width:375px;">{html}</div>'

# --- ENTRY POINT ---
if __name__ == '__main__':
    app.run(debug=True, use_reloader=False)import os
from email import policy
from email.parser import BytesParser
from flask import Flask, render_template_string, request, abort
from bs4 import BeautifulSoup
import requests
from urllib.parse import unquote
import re
import urllib.parse
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options

app = Flask(__name__)

EML_FOLDER = '/Users/jq7344/Documents/Email_Examples'

HTML_TEMPLATE = """
<!doctype html>
<title>Email Proof Tool</title>
<style>
    body {
        background-color: #00A8E0; /* AT&T blue */
        font-family: Arial, sans-serif;
        color: #fff;
    }
    .container {
        background: rgba(255,255,255,0.95);
        color: #222;
        max-width: 1000px;
        margin: 40px auto;
        padding: 30px;
        border-radius: 12px;
        box-shadow: 0 4px 16px rgba(0,0,0,0.1);
    }
    h1 {
        text-align: center;
        margin-bottom: 20px;
    }
    .logo {
        display: block;
        margin: 30px auto 10px auto;
        width: 120px;
    }
    label, select, input, h2, ul, li, strong {
        color: #222;
    }
    a { color: #0072ce; }
    select[name="eml_file"] {
        width: 100%;
        min-width: 300px;
        max-width: 1000px;
        white-space: normal;
        overflow-x: auto;
        font-size: 1em;
    }
    option {
        white-space: normal;
        word-break: break-all;
        max-width: 900px;
    }
    iframe {
        box-shadow: 0 4px 10px rgba(0,0,0,0.3);
        border: none;
        border-radius: 8px;
    }
    input[type="submit"] {
        background-color: #00A8E0;   /* AT&T blue */
        color: #fff;
        border: none;
        border-radius: 6px;
        padding: 8px 24px;
        font-size: 1em;
        cursor: pointer;
        box-shadow: 0 2px 6px rgba(0,0,0,0.08);
        transition: background 0.2s;
    }
    input[type="submit"]:hover {
        background-color: #0072ce;   /* Slightly darker blue on hover */
    }
    .link-wrap {
        word-break: break-all;
        white-space: normal;
        display: inline-block;
        max-width: 90vw;
        vertical-align: top;
    }
    .external-warning {
        background: #fff3cd;
        color: #856404;
        border: 1px solid #ffeeba;
        padding: 12px;
        border-radius: 6px;
        margin-bottom: 18px;
        font-weight: bold;
    }
    .preview-text {
        background: #e9ecef;
        color: #333;
        border-radius: 6px;
        padding: 10px;
        margin-bottom: 18px;
        font-style: italic;
    }
</style>
<div class="container">
    <img src="{{ url_for('static', filename='att_logo.png') }}" alt="AT&T Logo" class="logo">
    <h1>Email Proof Tool</h1>
    <form method="post">
        <label for="eml_file" style="font-weight: bold; margin-bottom: 10px; display: inline-block;">Select an email:</label>
        <select name="eml_file">
    {% for file in eml_files %}
        <option value="{{ file.filename }}" title="{{ file.subject }}" {% if file.filename == selected_file %}selected{% endif %}>
            {{ file.subject }}
        </option>
    {% endfor %}
    </select>
    <input type="submit" value="Open" style="margin-top: 10px;">
</form>
<ul>
{% for file in eml_files %}
    <li>
        {{ file.subject }}
        [<a href="{{ url_for('preview', filename=file.filename|urlencode) }}" target="_blank">Preview</a>]
    </li>
{% endfor %}
</ul>
    {% if selected_file %}
        <h2>HTML Proof</h2>
        <div class="external-warning">
            This Message Is From an External Sender<br>
            This message came from outside AT&amp;T. Click for additional detail.<br>
            <strong>From:</strong> {{ sender }}
        </div>
        <div class="preview-text">
            <strong>Preview Text:</strong><br>
            {{ preview_text }}
        </div>
        <iframe width="800" height="600" src="/preview/{{ selected_file|urlencode }}"></iframe>
    {% endif %}
    {% if html_content %}
        <h2>Links and Final Destinations</h2>
        <ul>
        {% for link, info in links.items() %}
            <li>
                <strong>Link Text:</strong> {{ info.text if info.text else 'N/A' }}<br>
                <strong>Original URL:</strong>
                <a href="{{ link }}" target="_blank" class="link-wrap">{{ link }}</a><br>
                <strong>Final Destination (with tracking):</strong>
                <a href="{{ info.final }}" target="_blank" class="link-wrap">{{ info.final }}</a>
            </li>
        {% endfor %}
        </ul>
    {% endif %}
    {% if alt_texts %}
    <div class="alt-text-review" style="background:#f8f9fa; color:#222; border-radius:6px; padding:10px; margin-bottom:18px;">
        <strong>Alt Text Review:</strong>
        <ul>
        {% for alt in alt_texts %}
            <li>{{ alt }}</li>
        {% endfor %}
        </ul>
    </div>
    {% endif %}
    {% if selected_file %}
    <h2>Alt Text Review</h2>
    <iframe width="800" height="200" src="/alt_text_review/{{ selected_file|urlencode }}"></iframe>
    {% endif %}
</div>
"""

def extract_html_from_eml(eml_path):
    with open(eml_path, 'rb') as f:
        msg = BytesParser(policy=policy.default).parse(f)
    html_content = None
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == 'text/html':
                html_content = part.get_content()
                break
    else:
        if msg.get_content_type() == 'text/html':
            html_content = msg.get_content()
    return html_content

def extract_proofpoint_url(url):
    # Try to extract the real URL from Proofpoint/urldefense links
    # Handles v2, v3, and common encodings
    # Example: ...__https://www.att.com/es-us/?source=...__;
    match = re.search(r'__([A-Za-z0-9\-_.~%:/?#\[\]@!$&\'()*+,;=]+);', url)
    if match:
        real_url = match.group(1)
        real_url = real_url.strip('_')
        real_url = urllib.parse.unquote(real_url)
        return real_url
    # Fallback: sometimes the URL is between double underscores
    match = re.search(r'__([^_]+)__', url)
    if match:
        real_url = match.group(1)
        real_url = urllib.parse.unquote(real_url)
        return real_url
    return url

def get_links_and_redirects(html_content):
    soup = BeautifulSoup(html_content, 'html.parser')
    links = {}
    for a in soup.find_all('a', href=True):
        url = a['href']
        link_text = a.get_text(strip=True)
        # Step 1: Extract from Proofpoint/urldefense if needed
        if 'urldefense.com' in url or 'proofpoint.com' in url:
            intermediate_url = extract_proofpoint_url(url)
        else:
            intermediate_url = url
        # Step 2: Follow redirects from the decoded URL
        try:
            resp = requests.get(intermediate_url, allow_redirects=True, timeout=30)
            final_url = resp.url
        except Exception:
            final_url = intermediate_url  # fallback to extracted or original
        links[url] = {
            'text': link_text,
            'final': final_url
        }
    return links

def get_eml_subject(eml_path):
    try:
        with open(eml_path, 'rb') as f:
            msg = BytesParser(policy=policy.default).parse(f)
        return msg['subject'] or os.path.basename(eml_path)
    except Exception:
        return os.path.basename(eml_path)

def resolve_with_selenium(url, timeout=20):
    chrome_options = Options()
    chrome_options.add_argument("--headless")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    # Specify the path to chromedriver if needed
    service = Service("/usr/local/bin/chromedriver")  # Update path if different
    driver = webdriver.Chrome(service=service, options=chrome_options)
    try:
        driver.set_page_load_timeout(timeout)
        driver.get(url)
        final_url = driver.current_url
    except Exception as e:
        final_url = url
    finally:
        driver.quit()
    return final_url

def extract_preview_text_and_sender(eml_path):
    preview_text = ""
    sender = ""
    with open(eml_path, 'rb') as f:
        msg = BytesParser(policy=policy.default).parse(f)
    # Get sender
    sender = msg.get('From', '')

    # Try to extract preview text from HTML using the marker
    html_content = None
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == 'text/html':
                html_content = part.get_content()
                break
    else:
        if msg.get_content_type() == 'text/html':
            html_content = msg.get_content()

    if html_content:
        # Look for the marker and extract the next line as preview text
        lines = html_content.splitlines()
        for i, line in enumerate(lines):
            if '<!--PREVIEW_TEXT_SNIPPET_STARTS_ON_NEXT_LINE-->' in line:
                # The preview text is expected to be on the next line
                if i + 1 < len(lines):
                    preview_text = lines[i + 1].strip()
                    # Remove HTML tags (including <span>)
                    preview_text = BeautifulSoup(preview_text, "html.parser").get_text()
                break

    # Fallback: Try common preview text headers
    if not preview_text:
        for header in ['X-ALT-TEXT', 'X-MS-Preview', 'X-MS-Exchange-Organization-MessagePreview']:
            if header in msg:
                preview_text = msg[header].strip()
                break

    # Fallback: Use the first line of the first text/plain part
    if not preview_text:
        if msg.is_multipart():
            for part in msg.walk():
                if part.get_content_type() == 'text/plain':
                    text = part.get_content().strip()
                    preview_text = text.splitlines()[0] if text else ""
                    break
        else:
            if msg.get_content_type() == 'text/plain':
                text = msg.get_content().strip()
                preview_text = text.splitlines()[0] if text else ""

    # Limit preview text to 200 chars for display
    preview_text = preview_text[:200] + ("..." if len(preview_text) > 200 else "")
    return preview_text, sender

def extract_alt_texts(html_content):
    soup = BeautifulSoup(html_content, 'html.parser')
    alt_texts = []
    for img in soup.find_all('img'):
        alt = img.get('alt')
        if alt:
            alt_texts.append(alt.strip())
    # Remove duplicates while preserving order
    alt_texts = list(dict.fromkeys(alt_texts))
    return alt_texts

@app.route('/', methods=['GET', 'POST'])
def index():
    eml_files = [f for f in os.listdir(EML_FOLDER) if f.lower().endswith('.eml')]
    eml_info = []
    for f in eml_files:
        subject = get_eml_subject(os.path.join(EML_FOLDER, f))
        eml_info.append({'filename': f, 'subject': subject})
    selected_file = eml_files[0] if eml_files else None
    html_content = None
    links = {}
    preview_text = ""
    sender = ""
    alt_texts = []
    if request.method == 'POST':
        selected_file = request.form['eml_file']
        selected_file = unquote(selected_file)
        eml_path = os.path.join(EML_FOLDER, selected_file)
        html_content = extract_html_from_eml(eml_path)
        preview_text, sender = extract_preview_text_and_sender(eml_path)
        if html_content:
            links = get_links_and_redirects(html_content)
            alt_texts = extract_alt_texts(html_content)
    return render_template_string(
        HTML_TEMPLATE,
        eml_files=eml_info,
        selected_file=selected_file,
        html_content=html_content,
        links=links,
        preview_text=preview_text,
        sender=sender,
        alt_texts=alt_texts  # <-- add this line
    )

@app.route('/preview/<path:filename>')
def preview(filename):
    filename = unquote(filename)
    eml_path = os.path.join(EML_FOLDER, filename)
    if not os.path.isfile(eml_path):
        abort(404)
    html_content = extract_html_from_eml(eml_path)
    if not html_content:
        html_content = "<p>No HTML content found in this email.</p>"
    return html_content

@app.route('/alt_text_review/<path:filename>')
def alt_text_review(filename):
    filename = unquote(filename)
    eml_path = os.path.join(EML_FOLDER, filename)
    if not os.path.isfile(eml_path):
        abort(404)
    html_content = extract_html_from_eml(eml_path)
    alt_texts = extract_alt_texts(html_content) if html_content else []
    return render_template_string("""
    <!doctype html>
    <title>Alt Text Review</title>
    <style>
        body { font-family: Arial, sans-serif; background: #f8f9fa; color: #222; }
        h2 { margin-top: 20px; }
        ul { margin-top: 10px; }
    </style>
    <h2>Alt Text Review</h2>
    {% if alt_texts %}
        <ul>
        {% for alt in alt_texts %}
            <li>{{ alt }}</li>
        {% endfor %}
        </ul>
    {% else %}
        <p>No alt text found in this email.</p>
    {% endif %}
    """, alt_texts=alt_texts)

if __name__ == '__main__':
    app.run(debug=True)
