import os
import shutil
import tempfile
import re
from flask import Flask, render_template_string, request, abort, send_file
from bs4 import BeautifulSoup
from markupsafe import Markup
import logging

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB max upload

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("html_alt_scanner")

# Global temp folder for uploaded images
TEMP_IMAGES_FOLDER = None


def setup_temp_image_folder():
    """Create a temporary folder for uploaded images"""
    global TEMP_IMAGES_FOLDER
    if TEMP_IMAGES_FOLDER and os.path.exists(TEMP_IMAGES_FOLDER):
        shutil.rmtree(TEMP_IMAGES_FOLDER)
    TEMP_IMAGES_FOLDER = tempfile.mkdtemp(prefix="html_scanner_")
    logger.info(f"Created temp image folder: {TEMP_IMAGES_FOLDER}")
    return TEMP_IMAGES_FOLDER


def extract_legal_section(html_content):
    """
    Extract legal section if present (<!--LEGAL--> or <!-- legal -->)
    Looks for content between <!--LEGAL--> and the next HTML comment or end
    Returns dict with legal content and HTML, or None
    """
    # Try to find the legal section - look for <!--LEGAL--> or similar patterns
    legal_pattern = r'<!--\s*/?LEGAL\s*-->(.*?)(?:<!--\s*/?[A-Z]|$)'
    legal_match = re.search(legal_pattern, html_content, re.DOTALL | re.IGNORECASE)
    
    if legal_match:
        legal_html = legal_match.group(1).strip()
        soup = BeautifulSoup(legal_html, 'html.parser')
        
        # Remove HTML tags but preserve structure
        for tag in soup(['script', 'style', 'meta', 'link']):
            tag.decompose()
        
        # Extract all text and clean up
        legal_text = soup.get_text().strip()
        # Remove extra whitespace
        legal_text = ' '.join(legal_text.split())
        
        if legal_text:
            logger.info(f"Found legal section: {legal_text[:80]}...")
            return {
                'html': legal_html,
                'text': legal_text
            }
    return None


def extract_snippets_from_dynamic_region(html_content):
    """
    Extract all snippet sections from <!--begin: dynamic content region-->
    Returns list of dicts with snippet_name, images, clickthrough
    """
    snippets = []
    
    # Find the dynamic content region
    start_marker = "<!--begin: dynamic content region-->"
    end_marker = "<!--end: dynamic content region-->"
    
    start_idx = html_content.find(start_marker)
    end_idx = html_content.find(end_marker)
    
    if start_idx == -1:
        logger.warning("Dynamic content region marker not found")
        return snippets
    
    if end_idx == -1:
        end_idx = len(html_content)
    
    dynamic_region = html_content[start_idx:end_idx]
    
    # Find all snippet markers: <!-- snippet_name -->
    snippet_pattern = r'<!--\s*([\w_-]+)\s*-->'
    snippet_matches = list(re.finditer(snippet_pattern, dynamic_region))
    
    logger.info(f"Found {len(snippet_matches)} snippet markers in dynamic region")
    
    # Process each snippet
    for i, match in enumerate(snippet_matches):
        snippet_name = match.group(1)
        snippet_start = match.start()
        
        # Find the end of this snippet (next snippet or end of region)
        if i + 1 < len(snippet_matches):
            snippet_end = snippet_matches[i + 1].start()
        else:
            snippet_end = len(dynamic_region)
        
        snippet_html = dynamic_region[snippet_start:snippet_end]
        
        # Extract images in this snippet
        try:
            soup = BeautifulSoup(snippet_html, 'html.parser')
        except:
            soup = BeautifulSoup(snippet_html, 'html.parser')
        
        images = []
        for img in soup.find_all('img'):
            src = img.get('src', '').strip()
            alt = img.get('alt', '').strip()
            images.append({
                'src': src,
                'alt': alt,
                'has_alt': bool(alt),
                'alt_length': len(alt)
            })
        
        # Find clickthrough for this snippet
        clickthrough_patterns = [
            rf"\$\{{\s*clickthrough\(\s*['\"]?{re.escape(snippet_name)}['\"]?\s*\)\s*\}}",
            rf"href\s*=\s*['\"]?\$\{{\s*clickthrough\(\s*['\"]?{re.escape(snippet_name)}['\"]?\s*\)\s*\}}['\"]?",
            rf"clickthrough\(\s*['\"]?{re.escape(snippet_name)}['\"]?\s*\)",
        ]
        
        clickthrough = "Not found"
        for pattern in clickthrough_patterns:
            match_obj = re.search(pattern, snippet_html)
            if match_obj:
                # Extract just the function part
                matched_text = match_obj.group(0)
                if 'href' in matched_text:
                    # Extract the ${clickthrough(...)} part
                    func_match = re.search(rf"\$\{{\s*clickthrough\(\s*['\"]?{re.escape(snippet_name)}['\"]?\s*\)\s*\}}", matched_text)
                    if func_match:
                        clickthrough = func_match.group(0)
                else:
                    clickthrough = matched_text
                break
        
        # If still not found, try a broader search
        if clickthrough == "Not found":
            broad_pattern = r"\$\{\s*clickthrough\([^)]*\)\s*\}"
            broad_match = re.search(broad_pattern, snippet_html)
            if broad_match:
                clickthrough = broad_match.group(0)
        
        snippets.append({
            'name': snippet_name,
            'images': images,
            'clickthrough': clickthrough,
            'html': snippet_html
        })
    
    return snippets


def sanitize_html_preview(html_content):
    """
    Sanitize HTML for safe preview display with snippet labels.
    Rewrite image paths to /images/ route.
    """
    # First, rewrite all image src paths to use /images/ route
    def rewrite_img_src(match):
        src = match.group(1)
        if src:
            # Get just the filename
            filename = os.path.basename(src)
            # Handle paths with backslashes (Windows style)
            filename = filename.replace('\\', '/').split('/')[-1]
            return f'src="/images/{filename}"'
        return match.group(0)
    
    # Rewrite all img src attributes
    html_content = re.sub(r'src=["\']([^"\']*)["\']', rewrite_img_src, html_content)
    
    soup = BeautifulSoup(html_content, 'html.parser')
    
    # Remove script and style tags
    for tag in soup(['script', 'style', 'meta', 'link', 'head']):
        tag.decompose()
    
    # Add visual snippet markers
    content_str = str(soup)
    snippet_pattern = r'(<!--\s*([\w_-]+)\s*-->)'
    content_str = re.sub(
        snippet_pattern,
        lambda m: f'<div style="border-left: 4px solid #667eea; padding: 10px; margin: 10px 0; background: #f0f4ff;"><strong style="color: #667eea;">📌 Snippet: {m.group(2)}</strong></div><!--{m.group(2)}-->',
        content_str
    )
    
    soup = BeautifulSoup(content_str, 'html.parser')
    
    # Remove dangerous attributes but keep img tags intact
    for tag in soup.find_all(True):
        if tag.name == 'img':
            # For img tags, keep: src, alt, width, height
            safe_attrs = ['src', 'alt', 'width', 'height', 'class', 'style']
        else:
            safe_attrs = ['class', 'id', 'style', 'src', 'alt', 'href', 'title', 'width', 'height']
        
        attrs_to_remove = [attr for attr in tag.attrs.keys() if attr not in safe_attrs]
        for attr in attrs_to_remove:
            del tag[attr]
    
    return str(soup)


HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>HTML Alt Text Scanner - Snippet Analysis</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
            background: #ffffff;
            min-height: 100vh;
            padding: 20px;
        }
        
        .container {
            max-width: 1600px;
            margin: 0 auto;
        }
        
        header {
            background: #00A1DE;
            padding: 30px;
            border-radius: 10px;
            margin-bottom: 20px;
            box-shadow: 0 4px 6px rgba(0,0,0,0.1);
        }
        
        header h1 {
            color: white;
            margin-bottom: 10px;
            font-size: 28px;
        }
        
        header p {
            color: rgba(255,255,255,0.9);
            font-size: 14px;
        }
        
        .upload-area {
            background: #E8F4F8;
            border: 3px dashed #00A1DE;
            border-radius: 10px;
            padding: 40px;
            text-align: center;
            cursor: pointer;
            transition: all 0.3s ease;
            margin-bottom: 20px;
        }
        
        .upload-area:hover {
            border-color: #00A1DE;
            background: #D4ECFD;
        }
        
        .upload-area.dragover {
            border-color: #00A1DE;
            background: #D4ECFD;
            transform: scale(1.02);
        }
        
        .upload-area input {
            display: none;
        }
        
        .upload-text {
            font-size: 16px;
            color: #333;
            margin-bottom: 10px;
        }
        
        .upload-hint {
            font-size: 13px;
            color: #999;
        }
        
        .main-content {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 20px;
            margin-bottom: 20px;
        }
        
        .panel {
            background: white;
            border-radius: 10px;
            box-shadow: 0 4px 6px rgba(0,0,0,0.1);
            overflow: hidden;
            display: flex;
            flex-direction: column;
            height: 750px;
        }
        
        .panel-header {
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 15px 20px;
            font-weight: 600;
            font-size: 16px;
        }
        
        .panel-content {
            padding: 20px;
            overflow-y: auto;
            flex: 1;
        }
        
        .snippet-section {
            border: 2px solid #667eea;
            border-radius: 8px;
            padding: 15px;
            margin-bottom: 20px;
            background: #f8f9ff;
        }
        
        .snippet-title {
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            color: white;
            padding: 10px 12px;
            border-radius: 5px;
            margin-bottom: 12px;
            font-weight: 600;
            font-size: 14px;
        }
        
        .image-item {
            padding: 12px;
            border-bottom: 1px solid #ddd;
            font-size: 13px;
            margin-bottom: 8px;
        }
        
        .image-item:last-child {
            border-bottom: none;
        }
        
        .image-src {
            word-break: break-all;
            color: #667eea;
            font-family: monospace;
            font-size: 11px;
            margin-bottom: 5px;
            padding: 5px;
            background: #f5f5f5;
            border-radius: 3px;
        }
        
        .image-alt {
            color: #333;
            margin-bottom: 8px;
            padding: 8px;
            background: #e8f5e9;
            border-left: 3px solid #66bb6a;
            border-radius: 3px;
            word-wrap: break-word;
        }
        
        .alt-missing {
            background: #ffe8e8;
            border-left-color: #d32f2f;
            color: #c62828;
            font-weight: 500;
        }
        
        .clickthrough-box {
            margin-top: 8px;
            padding: 8px;
            background: #fff3e0;
            border-left: 3px solid #ff9800;
            border-radius: 3px;
            font-family: monospace;
            font-size: 11px;
            word-break: break-all;
        }
        
        .alt-length {
            font-size: 11px;
            color: #999;
            margin-top: 3px;
        }
        
        .legal-section {
            background: #E0F2FE;
            border: 2px solid #0284C7;
            border-radius: 10px;
            padding: 20px;
            margin-bottom: 20px;
            box-shadow: 0 4px 6px rgba(0,0,0,0.1);
        }
        
        .legal-section h3 {
            color: #0284C7;
            margin-bottom: 12px;
            font-size: 16px;
        }
        
        .legal-content {
            color: #333;
            line-height: 1.6;
            font-size: 13px;
        }
        
        .stats {
            display: flex;
            justify-content: center;
            align-items: stretch;
            width: 100%;
            margin-bottom: 20px;
            gap: 32px;
        }
        
        .stat-card {
            background: #E6F3FF;
            border: 1px solid #D6E8FF;
            padding: 15px 30px;
            border-radius: 10px;
            box-shadow: 0 4px 6px rgba(0,0,0,0.1);
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            gap: 8px;
            flex: 1 1 0;
            min-width: 0;
            text-align: center;
            max-width: 300px;
        }
        
        .stat-number {
            font-size: 32px;
            font-weight: bold;
            color: #667eea;
        }
        
        .stat-label {
            font-size: 13px;
            color: #666;
            white-space: nowrap;
        }
        
        .html-preview {
            font-size: 13px;
            line-height: 1.6;
        }
        
        .html-preview img {
            max-width: 100%;
            height: auto;
            margin: 10px 0;
            border: 1px solid #ddd;
            border-radius: 5px;
        }
        
        .error {
            background: #ffebee;
            border: 1px solid #ef5350;
            color: #c62828;
            padding: 15px;
            border-radius: 5px;
            margin-bottom: 20px;
        }
        
        .success {
            background: #e8f5e9;
            border: 1px solid #66bb6a;
            color: #2e7d32;
            padding: 15px;
            border-radius: 5px;
            margin-bottom: 20px;
        }
        
        .loading {
            display: none;
            text-align: center;
            padding: 20px;
        }
        
        .spinner {
            border: 3px solid #f3f3f3;
            border-top: 3px solid #667eea;
            border-radius: 50%;
            width: 40px;
            height: 40px;
            animation: spin 1s linear infinite;
            margin: 0 auto 10px;
        }
        
        @keyframes spin {
            0% { transform: rotate(0deg); }
            100% { transform: rotate(360deg); }
        }
        
        @media (max-width: 1024px) {
            .main-content {
                grid-template-columns: 1fr;
            }
            .stats {
                flex-direction: column;
                gap: 16px;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <div style="text-align: center; padding: 20px 0;">
            <img src="/logo" alt="AT&T Logo" style="height: 60px; max-width: 200px; object-fit: contain;">
        </div>
        
        <header>
            <h1>📸 HTML Snippet Alt Text Scanner</h1>
            <p>Analyzes alt text within <!--begin: dynamic content region--> snippets</p>
        </header>
        
        <div class="upload-area" id="uploadArea">
            <input type="file" id="fileInput" accept=".html,.htm" />
            <div class="upload-text">📁 Drop HTML file here or click to select</div>
            <div class="upload-hint">Scans for <!--begin: dynamic content region--> sections</div>
        </div>

        <div style="margin-bottom: 20px;">
            <label style="display: block; background: #0070A0; padding: 15px 20px; border-radius: 10px; box-shadow: 0 4px 6px rgba(0,0,0,0.1); margin-bottom: 10px; color: white;">
                <strong>📷 Upload Images (Optional)</strong>
                <p style="color: rgba(255,255,255,0.9); font-size: 13px; margin-top: 5px;">Drop a folder of images or click to select files</p>
                <input type="file" id="imagesInput" multiple webkitdirectory mozdirectory style="margin-top: 10px; display: block;" />
            </label>
            <div id="imageDropZone" style="background: #FFFACD; border: 2px dashed #FFD700; padding: 20px; border-radius: 10px; text-align: center; color: #666; font-size: 13px; cursor: pointer;">
                📁 Or drag folder here
            </div>
        </div>
        
        <div id="messageArea"></div>
        <div class="loading" id="loading">
            <div class="spinner"></div>
            <p>Processing HTML file...</p>
        </div>
        
        {% if snippets %}
            <div class="stats">
                <div class="stat-card">
                    <div class="stat-number">{{ snippets|length }}</div>
                    <div class="stat-label">Total Snippets</div>
                </div>
                <div class="stat-card">
                    <div class="stat-number">{{ total_images }}</div>
                    <div class="stat-label">Total Images</div>
                </div>
                <div class="stat-card">
                    <div class="stat-number" style="color: #ef5350;">{{ images_missing_alt }}</div>
                    <div class="stat-label">Missing Alt Text</div>
                </div>
            </div>
            
            <div class="main-content">
                <div class="panel">
                    <div class="panel-header">🏷️ Snippet & Alt Text Analysis</div>
                    <div class="panel-content">
                        {% for snippet in snippets %}
                            <div class="snippet-section">
                                <div class="snippet-title">📌 {{ snippet.name }}</div>
                                
                                {% if snippet.images %}
                                    {% for img in snippet.images %}
                                        <div class="image-item">
                                            <div class="image-src" title="{{ img.src }}">📷 {{ img.src[:50] }}{% if img.src|length > 50 %}...{% endif %}</div>
                                            <div class="image-alt {% if not img.has_alt %}alt-missing{% endif %}">
                                                {% if img.has_alt %}
                                                    <strong>Alt:</strong> {{ img.alt }}
                                                {% else %}
                                                    <strong>⚠️ Missing alt text</strong>
                                                {% endif %}
                                            </div>
                                            {% if img.has_alt %}
                                                <div class="alt-length">Length: {{ img.alt_length }} characters</div>
                                            {% endif %}
                                        </div>
                                    {% endfor %}
                                {% else %}
                                    <div style="color: #999; font-size: 12px; padding: 10px; text-align: center;">No images in this snippet</div>
                                {% endif %}
                                
                                <div class="clickthrough-box">
                                    <strong>🔗 Clickthrough:</strong> {{ snippet.clickthrough }}
                                </div>
                            </div>
                        {% endfor %}
                    </div>
                </div>
                
                <div class="panel">
                    <div class="panel-header">👁️ HTML Preview (Snippets Labeled)</div>
                    <div class="panel-content">
                        <div class="html-preview">
                            {{ html_preview | safe }}
                        </div>
                    </div>
                </div>
            </div>
            
            {% if legal_section %}
                <div class="legal-section">
                    <h3>⚖️ Legal Section</h3>
                    <div class="legal-content">
                        {{ legal_section.text }}
                    </div>
                </div>
            {% endif %}
        {% else %}
            <div style="text-align: center; color: white; padding: 40px;">
                <p style="font-size: 18px;">Upload an HTML file with <!--begin: dynamic content region--> to get started</p>
            </div>
        {% endif %}
        
        <script>
            const uploadArea = document.getElementById('uploadArea');
            const imageDropZone = document.getElementById('imageDropZone');
            const fileInput = document.getElementById('fileInput');
            const imagesInput = document.getElementById('imagesInput');
            const loading = document.getElementById('loading');
            const messageArea = document.getElementById('messageArea');
            
            uploadArea.addEventListener('click', () => fileInput.click());
            imageDropZone.addEventListener('click', () => imagesInput.click());
            
            uploadArea.addEventListener('dragover', (e) => {
                e.preventDefault();
                uploadArea.classList.add('dragover');
            });
            uploadArea.addEventListener('dragleave', () => {
                uploadArea.classList.remove('dragover');
            });
            uploadArea.addEventListener('drop', (e) => {
                e.preventDefault();
                uploadArea.classList.remove('dragover');
                const files = e.dataTransfer.files;
                if (files.length > 0) {
                    fileInput.files = files;
                    uploadFile();
                }
            });
            
            // Image folder drop zone
            imageDropZone.addEventListener('dragover', (e) => {
                e.preventDefault();
                imageDropZone.style.background = '#FFE680';
                imageDropZone.style.borderColor = '#FFD700';
            });
            
            imageDropZone.addEventListener('dragleave', () => {
                imageDropZone.style.background = '#FFFACD';
                imageDropZone.style.borderColor = '#FFD700';
            });
            
            imageDropZone.addEventListener('drop', (e) => {
                e.preventDefault();
                imageDropZone.style.background = '#FFFACD';
                imageDropZone.style.borderColor = '#FFD700';
                
                const items = e.dataTransfer.items;
                const files = [];
                
                if (items) {
                    // Use DataTransferItemList interface
                    for (let i = 0; i < items.length; i++) {
                        if (items[i].kind === 'file') {
                            const file = items[i].getAsFile();
                            if (file.type.startsWith('image/')) {
                                files.push(file);
                            }
                        }
                    }
                } else {
                    // Use DataTransfer interface (fallback)
                    for (let i = 0; i < e.dataTransfer.files.length; i++) {
                        const file = e.dataTransfer.files[i];
                        if (file.type.startsWith('image/')) {
                            files.push(file);
                        }
                    }
                }
                
                if (files.length > 0) {
                    // Create FileList-like object
                    const dataTransfer = new DataTransfer();
                    files.forEach(file => dataTransfer.items.add(file));
                    imagesInput.files = dataTransfer.files;
                    
                    showMessage(`✅ ${files.length} image(s) ready. Upload HTML to process.`, 'success');
                }
            });
            
            fileInput.addEventListener('change', uploadFile);
            imagesInput.addEventListener('change', () => {
                const count = imagesInput.files.length;
                if (count > 0) {
                    showMessage(`✅ ${count} file(s) selected. Upload HTML to process.`, 'success');
                }
            });
            
            function uploadFile() {
                const file = fileInput.files[0];
                if (!file) return;
                if (!file.name.match(/\\.(html|htm)$/i)) {
                    showMessage('❌ Please select an HTML file (.html or .htm)', 'error');
                    return;
                }
                if (file.size > 50 * 1024 * 1024) {
                    showMessage('❌ File too large (max 50MB)', 'error');
                    return;
                }
                
                loading.style.display = 'block';
                messageArea.innerHTML = '';
                
                const formData = new FormData();
                formData.append('file', file);
                
                if (imagesInput.files.length > 0) {
                    for (let i = 0; i < imagesInput.files.length; i++) {
                        formData.append('images', imagesInput.files[i]);
                    }
                }
                
                fetch('/', {
                    method: 'POST',
                    body: formData
                })
                .then(response => response.text())
                .then(html => {
                    document.open();
                    document.write(html);
                    document.close();
                })
                .catch(error => {
                    loading.style.display = 'none';
                    showMessage('❌ Error: ' + error.message, 'error');
                });
            }
            
            function showMessage(text, type) {
                messageArea.innerHTML = `<div class="${type}">${text}</div>`;
            }
        </script>
    </div>
</body>
</html>
"""

@app.route('/logo')
def serve_logo():
    """Serve the AT&T logo"""
    logo_path = '/Users/jq7344/Desktop/python test/att.png'
    
    if not os.path.exists(logo_path):
        abort(404)
    
    try:
        return send_file(logo_path, mimetype='image/png')
    except Exception as e:
        logger.error(f"Error serving logo: {e}")
        abort(404)


@app.route('/', methods=['GET', 'POST'])
def index():
    if request.method == 'POST':
        if 'file' not in request.files:
            abort(400)
        
        file = request.files['file']
        if file.filename == '':
            abort(400)
        
        if not file.filename.lower().endswith(('.html', '.htm')):
            abort(400)
        
        try:
            html_content = file.read().decode('utf-8', errors='replace')
        except Exception as e:
            logger.error(f"Error reading file: {e}")
            abort(400)
        
        # Setup temp folder for this session
        setup_temp_image_folder()
        
        # Handle image uploads - save with basename only to avoid path issues
        image_files = request.files.getlist('images')
        if image_files:
            for img_file in image_files:
                if img_file and img_file.filename:
                    try:
                        # Use only the filename, not the full path
                        filename = os.path.basename(img_file.filename)
                        img_path = os.path.join(TEMP_IMAGES_FOLDER, filename)
                        img_file.save(img_path)
                        logger.info(f"Saved image: {filename}")
                    except Exception as e:
                        logger.error(f"Error saving image {img_file.filename}: {e}")
        
        # Extract snippets
        snippets = extract_snippets_from_dynamic_region(html_content)
        
        # Extract legal section if present
        legal_section = extract_legal_section(html_content)
        
        # Generate preview
        html_preview = sanitize_html_preview(html_content)
        
        # Calculate stats
        total_images = sum(len(s['images']) for s in snippets)
        images_missing_alt = sum(sum(1 for img in s['images'] if not img['has_alt']) for s in snippets)
        
        return render_template_string(
            HTML_TEMPLATE,
            snippets=snippets,
            legal_section=legal_section,
            html_preview=Markup(html_preview),
            total_images=total_images,
            images_missing_alt=images_missing_alt
        )
    
    # GET request - show empty form
    return render_template_string(HTML_TEMPLATE, snippets=None)


@app.route('/images/<filename>')
def serve_image(filename):
    """Serve uploaded images"""
    if not TEMP_IMAGES_FOLDER or not os.path.exists(TEMP_IMAGES_FOLDER):
        abort(404)
    
    file_path = os.path.join(TEMP_IMAGES_FOLDER, filename)
    
    # Security check - prevent directory traversal
    if not os.path.abspath(file_path).startswith(os.path.abspath(TEMP_IMAGES_FOLDER)):
        abort(403)
    
    if not os.path.exists(file_path):
        abort(404)
    
    try:
        return send_file(file_path)
    except Exception as e:
        logger.error(f"Error serving image {filename}: {e}")
        abort(404)


if __name__ == '__main__':
    print("\n" + "="*70)
    print("🚀 HTML Snippet Alt Text Scanner")
    print("="*70)
    print("📍 Open your browser: http://127.0.0.1:5003")
    print("   Analyzes: <!--begin: dynamic content region-->")
    print("="*70 + "\n")
    app.run(debug=True, port=5003, use_reloader=False)
