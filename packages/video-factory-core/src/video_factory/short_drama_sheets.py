"""Extract presentation-order frames from local masters and build the review bundle."""
from colorsys import rgb_to_hsv
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess

from .short_drama_review_bundle import (
    ReviewBundleError, VisualAuditImage, load_spec_from_manifest, plan_cut_boundary_frames, write_review_bundle,
)


def extract(master, indices, folder, ffmpeg):
    if not master.is_file():
        raise ReviewBundleError('REVIEW_MASTER_MISSING')
    folder.mkdir()
    frames = sorted(set(indices))
    expr = '+'.join(f'eq(n\\,{i})' for i in frames)
    args = [ffmpeg, '-nostdin', '-loglevel', 'error', '-protocol_whitelist', 'file,pipe',
            '-i', str(master.resolve()), '-map', '0:v:0', '-an', '-vf',
            f"select={expr},scale=384:384:force_original_aspect_ratio=decrease",
            '-fps_mode', 'vfr', '-threads', '1', str(folder / '%04d.png')]
    try:
        subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=600)
    except (OSError, subprocess.SubprocessError):
        raise ReviewBundleError('REVIEW_FRAME_EXTRACTION_FAILED') from None
    files = sorted(folder.glob('*.png'))
    if len(files) != len(frames):
        raise ReviewBundleError('REVIEW_FRAME_OUT_OF_RANGE')
    return dict(zip(frames, files))


def render_sheets(manifest, sequence, master, before, out_dir, *, fps=24, ffmpeg='ffmpeg'):
    try:
        from PIL import Image, ImageDraw, ImageStat
    except ImportError:
        raise ReviewBundleError('REVIEW_INSTALL_PILLOW_ON_EXECUTION_HOST') from None
    spec = load_spec_from_manifest(manifest)
    data = json.loads(sequence.read_text())
    shots = data['sequence']
    total = 0
    for shot in shots:
        if shot['master_start_frame'] != total or type(shot['frames']) is not int or shot['frames'] < 1:
            raise ReviewBundleError('REVIEW_NONCONTIGUOUS_SEQUENCE')
        total += shot['frames']
    cuts = plan_cut_boundary_frames(shots, fps=fps)
    grades, pigments = data['grade_samples'], data['sku_samples']
    if not cuts or not grades or not pigments or max(len(cuts), len(grades), len(pigments)) > 128:
        raise ReviewBundleError('REVIEW_INVALID_SHEET_SAMPLES')
    reference_frames = [s['frame'] if before else s.get('reference_frame') for s in grades]
    if any(type(n) != int or not 0 <= n < total for n in reference_frames):
        raise ReviewBundleError('REVIEW_GRADE_REFERENCE_REQUIRED')
    samples = grades + pigments
    for sample in samples:
        n = sample['frame']
        x, y, right, bottom = sample['roi']
        if type(n) != int or not 0 <= n < total or not (0 <= x < right <= 1 and 0 <= y < bottom <= 1):
            raise ReviewBundleError('REVIEW_INVALID_FRAME_OR_ROI')
    if out_dir.exists():
        raise ReviewBundleError('REVIEW_NEW_OUTPUT_DIRECTORY_REQUIRED')
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out_dir.parent) as temp:
        work = Path(temp)
        dest = work / 'bundle'
        dest.mkdir()
        selected = {n for cut in cuts for n in (cut.out_frame, cut.in_frame)}
        selected.update(s['frame'] for s in samples)
        if before is None: selected.update(reference_frames)
        final = extract(master, selected, work/'final', ffmpeg)
        original = extract(before, reference_frames, work/'before', ffmpeg) if before else final
        def cell(path, label, roi=None, pigment=False):
            with Image.open(path) as im:
                image = im.convert('RGB')
            tile = Image.new('RGB', (200, 222), '#202428')
            draw = ImageDraw.Draw(tile)
            if roi:
                w, h = image.size
                x, y, right, bottom = roi
                box = (int(x*w), int(y*h), min(w, max(int(x*w)+1, round(right*w))),
                       min(h, max(int(y*h)+1, round(bottom*h))))
                rgb = tuple(int(v) for v in ImageStat.Stat(image.crop(box)).median)
                ImageDraw.Draw(image).rectangle((box[0],box[1],box[2]-1,box[3]-1), outline='white')
                hue, sat, val = rgb_to_hsv(*(v/255 for v in rgb))
                value = f'HSV {hue*360:.0f} {sat*100:.0f}% {val*100:.0f}%' if pigment else f'RGB {rgb}'
                draw.rectangle((6,200,24,216), fill=rgb)
                draw.text((30,201), value)
            image.thumbnail((194,174))
            tile.paste(image, ((tile.width-image.width)//2, 2))
            draw.text((6,181), label)
            return tile
        def sheet(filename, tiles, columns):
            rows = (len(tiles)+columns-1)//columns
            canvas = Image.new('RGB', (columns*200, rows*222), '#202428')
            for index, tile in enumerate(tiles):
                canvas.paste(tile, (index%columns*200,index//columns*222))
            canvas.save(dest/filename, quality=82, optimize=True)
        names = [('audit_cuts','cut_boundary_contact_sheet.jpg'), ('audit_grade','scene_grade_comparison.jpg'),
                 ('audit_sku','sku_color_swatch_strip.jpg')]
        sheet(names[0][1], [cell(final[n], f'{label} {n}') for c in cuts for label,n in
                            [('OUT',c.out_frame),('IN',c.in_frame)]], 4)
        grade_tiles = []
        for sample, ref in zip(grades, reference_frames):
            label = 'Before' if before else 'Reference'
            grade_tiles.append(cell(original[ref], f'{label} {ref}', sample['roi']))
            n = sample['frame']
            grade_tiles.append(cell(final[n], f'Grade {n}', sample['roi']))
        sheet(names[1][1], grade_tiles, 4)
        sheet(names[2][1], [cell(final[s['frame']], f"SKU {s['frame']}", s['roi'], True) for s in pigments],
              min(4,len(pigments)))
        sections = {section for section,_ in names}
        images = tuple(img for img in spec.images if img.section not in sections)
        images += tuple(VisualAuditImage(section, name, dest/name) for section,name in names)
        receipt = write_review_bundle(manifest, dest, spec=replace(spec, images=images))
        receipt.update(html_path=str(out_dir/'review.html'), receipt_path=str(out_dir/'review_bundle_receipt.json'))
        (dest/'review_bundle_receipt.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+'\n')
        dest.rename(out_dir)
    return receipt
