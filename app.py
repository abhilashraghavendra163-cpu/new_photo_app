import os
import math
import threading
from flask import Flask, render_template, request, jsonify, send_file
from PIL import Image, ImageOps, ImageDraw, ImageFilter
import io
import base64

app = Flask(__name__)

# Helper to process a single poster
def create_single_poster(batch, config, is_preview=False):
    DPI = 300
    POSTER_W = int(config['posterWidth'] * DPI)
    POSTER_H = int(config['posterHeight'] * DPI)
    PHOTO_W = int(config['photoWidth'] * DPI)
    PHOTO_H = int(config['photoHeight'] * DPI)
    
    cols = config['cols']
    rows = config['rows']
    
    GAP_X = int(((config['posterWidth'] - (cols * config['photoWidth'])) / (cols + 1)) * DPI)
    GAP_Y = int(((config['posterHeight'] - (rows * config['photoHeight'])) / (rows + 1)) * DPI)

    bg_color = config.get('bgColor', '#ffffff')
    poster = Image.new('RGB', (POSTER_W, POSTER_H), color=bg_color)
    
    placements = []
    
    for i, img_path in enumerate(batch):
        try:
            with Image.open(img_path) as img:
                img = ImageOps.exif_transpose(img)
                img = img.convert('RGBA')
                fitting_mode = config.get('fittingMode', 'rotate')
                
                # Determine position based on grid layout
                col = i % cols
                row = i // cols
                paste_x = GAP_X + col * (PHOTO_W + GAP_X)
                paste_y = GAP_Y + row * (PHOTO_H + GAP_Y)
                
                # Calculate resizing targets
                is_polaroid = config.get('polaroidStyle', False)
                if is_polaroid:
                    polaroid_alignment = config.get('polaroidAlignment', 'top')
                    bottom_margin_pct = config.get('polaroidBottomMargin', 0.20)
                    
                    left_margin = int(PHOTO_W * 0.07)
                    top_margin = int(PHOTO_H * 0.07)
                    right_margin = left_margin
                    bottom_margin = int(PHOTO_H * bottom_margin_pct)
                    target_w = PHOTO_W - left_margin - right_margin
                    target_h = PHOTO_H - top_margin - bottom_margin
                else:
                    target_w = PHOTO_W
                    target_h = PHOTO_H
                
                # Resize Image
                if fitting_mode == 'rotate':
                    is_target_landscape = target_w > target_h
                    is_image_landscape = img.width > img.height
                    if is_target_landscape != is_image_landscape:
                        img = img.rotate(90, expand=True)
                    img.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
                elif fitting_mode == 'crop':
                    img = ImageOps.fit(img, (target_w, target_h), method=Image.Resampling.LANCZOS)
                else:
                    img.thumbnail((target_w, target_h), Image.Resampling.LANCZOS)
                
                # Center/Align if shrunk
                pad_x = (target_w - img.width) // 2
                
                if is_polaroid and polaroid_alignment == 'top':
                    pad_y = 0
                else:
                    pad_y = (target_h - img.height) // 2
                
                if config.get('autoSharpen'):
                    img = img.filter(ImageFilter.SHARPEN)
                if config.get('colorStyle') == 'bw':
                    img = ImageOps.grayscale(img).convert('RGBA')
                
                # Construct Polaroid frame if active
                if is_polaroid:
                    # Apply corner rounding to photo INSIDE Polaroid frame if requested
                    if config.get('cornerRadius', 0) > 0:
                        radius = int(config['cornerRadius'] * DPI)
                        radius = min(radius, img.size[0] // 2, img.size[1] // 2)
                        mask_img = Image.new('L', img.size, 0)
                        draw = ImageDraw.Draw(mask_img)
                        draw.rounded_rectangle((0, 0, img.size[0], img.size[1]), radius=radius, fill=255)
                        img.putalpha(mask_img)
                        photo_mask = img
                    else:
                        photo_mask = None
                        
                    card = Image.new('RGBA', (PHOTO_W, PHOTO_H), color='#ffffff')
                    if photo_mask:
                        card.paste(img, (left_margin + pad_x, top_margin + pad_y), photo_mask)
                    else:
                        card.paste(img, (left_margin + pad_x, top_margin + pad_y))
                        
                    draw_card = ImageDraw.Draw(card)
                    if config.get('cornerRadius', 0) > 0:
                        draw_card.rounded_rectangle(
                            [left_margin + pad_x, top_margin + pad_y, left_margin + pad_x + img.width - 1, top_margin + pad_y + img.height - 1],
                            radius=radius, outline='#d1d5db', width=2
                        )
                    else:
                        draw_card.rectangle(
                            [left_margin + pad_x, top_margin + pad_y, left_margin + pad_x + img.width - 1, top_margin + pad_y + img.height - 1],
                            outline='#d1d5db', width=2
                        )
                    img = card
                else:
                    paste_x += pad_x
                    paste_y += pad_y
                
                # Add rounded corners to the standard layout (or outer boundary)
                # Note: For Polaroid frame, we only round the photo inside, keeping the outer frame classic & square
                if config.get('cornerRadius', 0) > 0 and not is_polaroid:
                    radius = int(config['cornerRadius'] * DPI)
                    mask_img = Image.new('L', img.size, 0)
                    draw = ImageDraw.Draw(mask_img)
                    draw.rounded_rectangle((0, 0, img.size[0], img.size[1]), radius=radius, fill=255)
                    img.putalpha(mask_img)
                    mask = img
                else:
                    mask = None
                    
                placements.append((img, paste_x, paste_y, mask))
        except Exception as e:
            print(f"Error processing {img_path}: {e}")

    # Apply Shadows
    shadow_intensity = config.get('dropShadow', 0)
    if shadow_intensity > 0 and placements:
        opacity = int((shadow_intensity / 100.0) * 200) # Max 200/255 opacity
        blur_radius = int((0.01 + (shadow_intensity / 100.0) * 0.08) * DPI) # 0.01 to 0.09 inches
        offset = int((0.01 + (shadow_intensity / 100.0) * 0.04) * DPI) # 0.01 to 0.05 inches
        
        shadows_layer = Image.new('RGBA', poster.size, (0, 0, 0, 0))
        shadows_draw = ImageDraw.Draw(shadows_layer)
        radius = int(config.get('cornerRadius', 0) * DPI)
        for img, x, y, _ in placements:
            if radius > 0:
                shadows_draw.rounded_rectangle([x, y, x + img.width, y + img.height], radius=radius, fill=(0, 0, 0, opacity))
            else:
                shadows_draw.rectangle([x, y, x + img.width, y + img.height], fill=(0, 0, 0, opacity))
        
        shadows_layer = shadows_layer.filter(ImageFilter.GaussianBlur(radius=blur_radius))
        poster.paste(shadows_layer, (offset, offset), shadows_layer)

    # Paste Images
    for img, x, y, mask in placements:
        if mask:
            poster.paste(img, (x, y), mask)
        else:
            poster.paste(img, (x, y))

    # Draw Crop Marks
    if config['cropMarks']:
        draw = ImageDraw.Draw(poster)
        
        # Calculate brightness of background to decide line color
        bg_hex = config.get('bgColor', '#ffffff').lstrip('#')
        if len(bg_hex) == 6:
            bg_r, bg_g, bg_b = tuple(int(bg_hex[i:i+2], 16) for i in (0, 2, 4))
            brightness = (bg_r * 299 + bg_g * 587 + bg_b * 114) / 1000
            line_color = (255, 255, 255) if brightness < 128 else (0, 0, 0)
        else:
            line_color = (0, 0, 0)
            
        line_width = 4
        cross_len = int(0.5 * DPI)
        
        for c in range(cols + 1):
            x = int(GAP_X / 2 + c * (PHOTO_W + GAP_X))
            for r in range(rows + 1):
                y = int(GAP_Y / 2 + r * (PHOTO_H + GAP_Y))
                draw.line([(x, max(0, y - cross_len//2)), (x, min(POSTER_H, y + cross_len//2))], fill=line_color, width=line_width)
                draw.line([(max(0, x - cross_len//2), y), (min(POSTER_W, x + cross_len//2), y)], fill=line_color, width=line_width)

    return poster

def create_demo_photos():
    demo_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'demo_photos')
    if not os.path.exists(demo_dir):
        os.makedirs(demo_dir)
        
    valid_exts = ('.jpg', '.jpeg', '.png')
    valid_files = [f for f in os.listdir(demo_dir) if f.lower().endswith(valid_exts)]
    if len(valid_files) >= 18:
        return demo_dir
        
    gradients = [
        ((255, 95, 109), (255, 195, 113)), # Sunset Neon
        ((33, 147, 176), (109, 213, 237)), # Ocean breeze
        ((18, 194, 233), (196, 113, 237)), # Purple Rain
        ((44, 62, 80), (76, 161, 175)), # Slate Green
        ((253, 116, 108), (255, 144, 104)), # Coral Neon
        ((11, 73, 119), (83, 160, 253)), # Midnight Sky
        ((252, 74, 26), (247, 177, 85)), # Bright Orange-Yellow
        ((142, 68, 173), (243, 156, 18)), # Royal Purple-Orange
        ((74, 86, 157), (220, 20, 60)), # Indigo Rose
        ((17, 153, 142), (56, 239, 125)), # Mint Green
        ((236, 0, 140), (252, 103, 103)), # Hot Pink
        ((65, 67, 69), (35, 37, 38)), # Dark Charcoal
        ((248, 80, 50), (231, 56, 39)), # Crimson Fire
        ((23, 234, 228), (228, 23, 234)), # Cyan Magenta
        ((9, 198, 249), (4, 93, 233)), # Summer Blue
        ((255, 238, 0), (255, 0, 128)), # Gold Pink
        ((111, 134, 214), (255, 203, 255)), # Pastel Lilac
        ((43, 192, 228), (234, 236, 198)) # Light Aqua
    ]
    
    for idx, (color1, color2) in enumerate(gradients):
        w, h = (1200, 1800) if idx % 2 == 0 else (1800, 1200)
        img = Image.new('RGB', (w, h))
        draw = ImageDraw.Draw(img)
        
        for y in range(h):
            r = int(color1[0] + (color2[0] - color1[0]) * (y / h))
            g = int(color1[1] + (color2[1] - color1[1]) * (y / h))
            b = int(color1[2] + (color2[2] - color1[2]) * (y / h))
            draw.line([(0, y), (w, y)], fill=(r, g, b))
            
        overlay_draw = ImageDraw.Draw(img, 'RGBA')
        cx, cy = w // 2, h // 2
        r_circle = min(w, h) // 4
        overlay_draw.ellipse(
            [cx - r_circle, cy - r_circle, cx + r_circle, cy + r_circle],
            fill=(255, 255, 255, 40), outline=(255, 255, 255, 80)
        )
        
        img.save(os.path.join(demo_dir, f"sample_{idx + 1}.jpg"), "JPEG", quality=90)
        
    return demo_dir

@app.route('/')
def index():
    demo_dir = create_demo_photos()
    return render_template('index.html', demo_folder=demo_dir)

@app.route('/preview', methods=['POST'])
def preview():
    data = request.json
    input_folder = data['inputFolder']
    
    if not os.path.exists(input_folder):
        return jsonify({'error': 'Input folder does not exist!'})
        
    valid_exts = ('.jpg', '.jpeg', '.png')
    image_files = sorted([f for f in os.listdir(input_folder) if f.lower().endswith(valid_exts)])
    
    if not image_files:
        return jsonify({'error': 'No images found in the folder!'})
        
    if data.get('shufflePhotos'):
        import random
        random.seed(42) # Consistent shuffle
        random.shuffle(image_files)
        
    # Get requested batch of photos based on previewIdx
    preview_idx = data.get('previewIdx', 0)
    photos_per_poster = data['cols'] * data['rows']
    start_idx = preview_idx * photos_per_poster
    end_idx = start_idx + photos_per_poster
    batch_files = image_files[start_idx:end_idx]
    
    # Fallback if page selection goes out of bounds (e.g. if layout changed or files deleted)
    if not batch_files:
        batch_files = image_files[:photos_per_poster]
        
    # Fill all remaining empty slots in the preview page by cycling through the available photos!
    if len(batch_files) < photos_per_poster and image_files:
        while len(batch_files) < photos_per_poster:
            needed = photos_per_poster - len(batch_files)
            batch_files.extend(image_files[:needed])
            
    batch_paths = [os.path.join(input_folder, f) for f in batch_files]
    
    poster = create_single_poster(batch_paths, data, is_preview=True)
    
    # Keep preview resolution very high (HD)
    poster.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
    buffered = io.BytesIO()
    poster.save(buffered, format="JPEG", quality=80)
    img_str = base64.b64encode(buffered.getvalue()).decode()
    
    return jsonify({'image': 'data:image/jpeg;base64,' + img_str, 'total_photos': len(image_files)})

@app.route('/process_single', methods=['POST'])
def process_single():
    data = request.json
    input_folder = data['inputFolder']
    output_folder = data['outputFolder']
    poster_idx = data['posterIdx']
    
    if not os.path.exists(output_folder):
        os.makedirs(output_folder)
        
    valid_exts = ('.jpg', '.jpeg', '.png')
    image_files = sorted([f for f in os.listdir(input_folder) if f.lower().endswith(valid_exts)])
    
    if data.get('shufflePhotos'):
        import random
        random.seed(42) # Consistent shuffle
        random.shuffle(image_files)
    
    photos_per_poster = data['cols'] * data['rows']
    start_idx = poster_idx * photos_per_poster
    end_idx = start_idx + photos_per_poster
    batch_paths = [os.path.join(input_folder, f) for f in image_files[start_idx:end_idx]]
    
    if not batch_paths:
        return jsonify({'success': False, 'error': 'No images for this poster.'})
        
    poster = create_single_poster(batch_paths, data)
    output_ext = data.get('exportFormat', 'jpg')
    if output_ext == 'single_pdf':
        output_ext = 'jpg'  # Save as temporary JPEGs to be merged later
    output_path = os.path.join(output_folder, f"Poster_{poster_idx + 1}.{output_ext}")
    
    if output_ext == 'pdf':
        poster.save(output_path, "PDF", resolution=300.0)
    elif output_ext == 'png':
        poster.save(output_path, "PNG", dpi=(300, 300))
    else:
        poster.save(output_path, "JPEG", quality=95, dpi=(300, 300))
        
    return jsonify({'success': True, 'saved': output_path})

@app.route('/merge_pdf', methods=['POST'])
def merge_pdf():
    data = request.json
    output_folder = data['outputFolder']
    total_posters = data['totalPosters']
    
    opened_files = []
    
    for i in range(total_posters):
        path = os.path.join(output_folder, f"Poster_{i + 1}.jpg")
        if os.path.exists(path):
            img = Image.open(path) # Removed .convert('RGB') to prevent MemoryError
            opened_files.append((img, path))
            
    if opened_files:
        first_img, _ = opened_files[0]
        images = [img for img, _ in opened_files[1:]]
        output_path = os.path.join(output_folder, "All_Posters.pdf")
        
        first_img.save(output_path, "PDF", resolution=300.0, save_all=True, append_images=images)
        
        for img, _ in opened_files:
            img.close()
            
        for _, path in opened_files:
            try:
                os.remove(path)
            except:
                pass
            
    return jsonify({'success': True})

@app.route('/choose_folder')
def choose_folder():
    import subprocess
    import sys
    
    script = (
        "import tkinter as tk; "
        "from tkinter import filedialog; "
        "root = tk.Tk(); "
        "root.withdraw(); "
        "root.attributes('-topmost', True); "
        "folder_path = filedialog.askdirectory(); "
        "root.destroy(); "
        "print(folder_path)"
    )
    try:
        # Run Tkinter in a separate process to avoid thread safety issues in Flask
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            check=True
        )
        folder_path = result.stdout.strip()
    except Exception as e:
        print(f"Error running folder dialog in subprocess: {e}")
        folder_path = ""
        
    return jsonify({'folder': folder_path})

if __name__ == '__main__':
    app.run(debug=True, port=5000)
