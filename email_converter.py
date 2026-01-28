import os
import re
from bs4 import BeautifulSoup
import email
from email import policy
from email.parser import BytesParser

eml_folder = '/Users/jq7344/Documents/Email_Examples'
output_folder = '/Users/jq7344/Documents/HTML_Test_Files'

PREVIEW_MARKER = "<!--PREVIEW_TEXT_SNIPPET_STARTS_ON_NEXT_LINE-->"

os.makedirs(output_folder, exist_ok=True)

def extract_preview_text(html):
    # 1. Try marker first
    lines = html.splitlines()
    for i, line in enumerate(lines):
        if PREVIEW_MARKER in line:
            for nxt in lines[i+1:]:
                raw = nxt.strip()
                if raw:
                    raw = re.sub(r'<[^>]+>', '', raw)
                    return raw.strip()
    # 2. Try hidden divs/spans
    soup = BeautifulSoup(html, "lxml")
    # Look for div or span with display:none or opacity:0 or max-height:0
    for tag in soup.find_all(['div', 'span']):
        style = tag.get('style', '').replace(' ', '').lower()
        if any(x in style for x in ['display:none', 'opacity:0', 'max-height:0', 'max-width:0', 'font-size:1px']):
            text = tag.get_text(strip=True)
            if text:
                return text
    # 3. Fallback: first non-empty line of text
    for line in lines:
        raw = re.sub(r'<[^>]+>', '', line).strip()
        if raw:
            return raw
    return ""

for filename in os.listdir(eml_folder):
    if filename.lower().endswith('.eml'):
        eml_path = os.path.join(eml_folder, filename)
        output_html_path = os.path.join(
            output_folder, os.path.splitext(filename)[0] + '.html'
        )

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

        if html_content:
            preview_text = extract_preview_text(html_content)
            with open(output_html_path, 'w', encoding='utf-8') as f:
                f.write(html_content)
            print(f"Converted {filename} to {output_html_path}")
            if preview_text:
                print(f"Preview text: {preview_text}")
            else:
                print("No preview text found.")
        else:
            print(f"No HTML part found in {filename}")