"""Where the webcam is in a gaming stream.

The webcam is found by the one thing a webcam always has and a game almost never has: a straight
border that stays in the same place in every frame.

Runs against the code directly, with its own empty data folder."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
os.environ["ANHY_DATA"] = tempfile.mkdtemp(prefix="pc-facecam-")
sys.path.insert(0, ".")
import numpy as np
from anhy import facecam, render
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)

work = tempfile.mkdtemp(prefix="pc-facecam-work-")
FRAMES = "100"          # four seconds at 25 frames. Noise does not compress, so the picture stays small.
NOISE = "nullsrc=s=1280x720:r=25,noise=alls=24:allf=t"


def make(name, extra, where="0:0"):
    """A video with a moving background and one still box in it.

    The background is noise, which never repeats, so the only straight line that stays in the
    same place is the edge of the box."""
    path = os.path.join(work, name)
    subprocess.run(["ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", NOISE,
                    "-f", "lavfi", "-i", extra,
                    "-filter_complex", f"[0:v][1:v]overlay={where}[v]", "-map", "[v]",
                    "-frames:v", FRAMES,
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path], check=True)
    return path


try:
    # ---- a webcam in the top-left: a still, lit box
    cam = make("cam.mp4", "color=c=0xC08050:size=300x170:rate=25")
    box = facecam.detect(cam)
    check("a webcam in the top-left is found", (box or {}).get("corner"), "top-left")
    # Detected bounds include a small proxy-resolution safety gutter and stay clipped to source bounds.
    check("the detected box covers the camera with a small safety gutter",
          (box or {}).get("x") == 0 and (box or {}).get("y") == 0
          and 300 <= (box or {}).get("w", 0) <= 316 and 170 <= (box or {}).get("h", 0) <= 186, True)
    check("it is sure of it", (box or {}).get("conf"), "high")
    detected_cam_box = [box[k] for k in ("x", "y", "w", "h")]

    # ---- the same box in another corner
    cam_br = make("cam_br.mp4", "color=c=0xC08050:size=300x170:rate=25", where="980:500")
    box = facecam.detect(cam_br)
    check("a webcam in the bottom-right is found too", (box or {}).get("corner"), "bottom-right")
    check("its position is right and includes the camera boundary",
          (box or {}).get("x", 9999) <= 980 and (box or {}).get("x", 9999) >= 964, True)

    # Regression: the bright lower half makes a stronger horizontal edge than the real
    # camera top. The old ranking picked y=300 (nose level), losing 180 pixels of head.
    headcam = os.path.join(work, "dark-forehead.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    "color=c=0x404050:s=1280x720:r=25,noise=alls=80:allf=t",
                    "-f", "lavfi", "-i",
                    "color=c=0x101020:s=360x400:r=25,"
                    "drawbox=x=0:y=180:w=360:h=220:color=0xC08050:t=fill,"
                    "drawbox=x=160:y=20:w=40:h=24:color=lime:t=fill",
                    "-filter_complex", "[0:v][1:v]overlay=920:120[v]", "-map", "[v]",
                    "-frames:v", FRAMES, "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", headcam], check=True)
    head_box = facecam.detect(headcam)
    check("a stronger nose-level edge must not replace the actual camera top",
          head_box is not None and head_box["y"] <= 120
          and head_box["y"] + head_box["h"] >= 520 and head_box["conf"] == "high")
    # Even a model that suggests only the bright lower half must get the enclosing camera.
    hinted_head = facecam.detect(headcam, ask=lambda jpeg: {
        "looked": True, "box": (920 / 1280, 300 / 720, 360 / 1280, 220 / 720)})
    check("an AI hint at nose level is expanded upwards to include the head",
          hinted_head is not None and hinted_head["y"] <= 120)
    with patch.object(facecam, "_full_frame", return_value=np.vstack([
            np.zeros((100, 320)), np.full((80, 320), 255)])):
        snapped = facecam._snap("unused", (230, 90, 320, 170), 320, 180, span=0.12)
    check("source edge refinement never moves the top down into a face", snapped[1] <= 90)

    # ---- a video with no webcam in it: nothing that stays still, so nothing is found
    plain = os.path.join(work, "plain.mp4")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", NOISE, "-frames:v", FRAMES,
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", plain], check=True)
    check("a video with nothing still in it finds no webcam", (facecam.detect(plain) or {}).get("conf", "none"), "none")

    # ---- a file that cannot be read must not stop a job
    check("a file that cannot be read gives nothing, not an error",
          facecam.detect(os.path.join(work, "nope.mp4")), None)

    # ---- the job hands the webcam on to the render
    from anhy import jobs
    check("split framing is accepted in clip settings", jobs.clean_options({"layout": "split"})["layout"], "split")
    job = {"source_path": cam}
    box = jobs._facecam(job)
    check("the job finds the webcam for its clips", bool(box), True)
    check("the job keeps it on the job", "facecam" in job, True)
    check("the job passes through the padded camera box",
          300 <= box[2] <= 316 and 170 <= box[3] <= 186, True)
    check("a job with no video finds no webcam", jobs._facecam({"source_path": os.path.join(work, "nope.mp4")}), None)

    # ---- URL jobs can be scouted before their full video download is ready. The actual clip source
    # is available by render time, and must be used to resolve the selected split layout.
    url_job = {"source": {"type": "url"}, "source_path": ""}
    url_clip = {"layout": "split"}
    with patch.object(jobs, "_facecam_path", return_value=detected_cam_box) as detect:
        attached = jobs._attach_render_facecam(url_job, url_clip, Path(cam))
    check("split rendering retries facecam detection against its actual source", attached, detected_cam_box)
    check("the detected webcam is attached to the clip", url_clip.get("facecam"), detected_cam_box)
    check("full-source detection is cached on the job", url_job.get("facecam"), detected_cam_box)
    check("an existing facecam is reused without another scan",
          jobs._attach_render_facecam(url_job, {"layout": "split"}, Path(cam)), detected_cam_box)
    check("non-camera layouts do not trigger a facecam scan",
          jobs._attach_render_facecam({}, {"layout": "blur"}, Path(cam)), None)

    stale_job = {"source_path": cam, "facecam": [0, 85, 300, 85]}
    stale_clip = {"layout": "split", "facecam": [0, 85, 300, 85]}
    with patch.object(jobs, "_facecam_path", return_value=detected_cam_box) as detect:
        jobs._attach_render_facecam(stale_job, stale_clip, Path(cam))
        check("re-rendering an old clip remeasures a cached nose-level crop", detect.call_count, 1)
        check("re-render replaces the old cropped box", stale_clip["facecam"], detected_cam_box)
        jobs._attach_render_facecam(stale_job, stale_clip, Path(cam))
        check("the corrected camera is cached after one refresh", detect.call_count, 1)

    # ---- a webcam that is square and runs along one edge, not into a corner
    sq = make("cam_sq.mp4", "color=c=0xC08050:size=360x355:rate=25", where="920:165")
    box = facecam.detect(sq)
    check("a square webcam along an edge is found", (box or {}).get("corner"), "right")
    check("it starts at or just before the camera boundary", 900 <= (box or {}).get("x", 0) <= 920, True)
    check("it covers the camera height with a small safety gutter", 355 <= (box or {}).get("h", 0) <= 371, True)

    # ---- one frame goes to the AI, and its answer is measured again before it is used
    def say(looked, box=None):
        return lambda jpeg: {"looked": looked, "box": box}

    box = facecam.detect(sq, ask=say(True, (0.71, 0.22, 0.29, 0.44)))      # rough, as a model gives it
    check("the AI suggestion is snapped and padded around the camera", 900 <= (box or {}).get("x", 0) <= 920, True)
    check("the rough AI box covers the camera height with a safety gutter",
          355 <= (box or {}).get("h", 0) <= 371, True)
    check("it is still sure of it", (box or {}).get("conf"), "high")
    check("the AI saying there is no webcam is believed", facecam.detect(sq, ask=say(True, None)), None)
    box = facecam.detect(sq, ask=say(True, (0.02, 0.02, 0.06, 0.06)))      # a box on nothing at all
    check("a box that lands on nothing is thrown away and the search carries on",
          abs((box or {}).get("x", 0) - 920) <= 16, True)
    box = facecam.detect(sq, ask=say(False))                              # a model that only reads text
    check("a model that cannot look at pictures changes nothing", abs((box or {}).get("x", 0) - 920) <= 16, True)

    # ---- what the model's one line is turned into
    from unittest.mock import patch
    from anhy import brain, ai as _ai
    with patch.object(_ai, "see", return_value=("CAME x=71% y=20% w=29% h=38%", 0, 0)):
        got = brain.look_for_facecam(b"jpeg")
    check("the box in the model's answer is read", [round(v, 2) for v in (got["box"] or ())],
          [0.71, 0.20, 0.29, 0.38])
    with patch.object(_ai, "see", return_value=("NO CAM", 0, 0)):
        check("'no cam' is read as no webcam", brain.look_for_facecam(b"jpeg"), {"looked": True, "box": None})
    with patch.object(_ai, "see", return_value=("I am a text model.", 0, 0)):
        check("an answer that is neither is not believed", brain.look_for_facecam(b"jpeg")["looked"], False)

    # ---- the layout: the game fills the screen and the webcam sits in the corner
    f = render._filter("gameplay", 1920, [0, 0, 300, 170])
    check("the game fills the screen", "scale=1080:1920" in f and "crop=1080:1920" in f, True)
    check("the webcam is cropped out of the source", "crop=300:170:0:0" in f, True)
    check("the webcam is put in the corner", "overlay=" in f, True)
    check("without a webcam the game simply fills the screen",
          "scale=1080:1920" in render._filter("gameplay", 1920, None) and "overlay=" not in render._filter("gameplay", 1920, None), True)
    check("the layout is offered to the user", "gameplay" in render.LAYOUTS, True)

    # ---- the split layout puts the streamer above a crop of gameplay
    cam_box = [980, 35, 250, 180]
    gx, gy, gw, gh = render._split_game_crop(1280, 720, cam_box)
    check("the lower gameplay crop avoids the webcam when there is room",
          not (gx < cam_box[0] + cam_box[2] + 25 and gx + gw > cam_box[0] - 25
               and gy < cam_box[1] + cam_box[3] + 14 and gy + gh > cam_box[1] - 14), True)
    split = render._filter("split", 1920, cam_box, src_w=1280, src_h=720)
    check("the split layout is offered to the user", "split" in render.LAYOUTS, True)
    check("split fills a vertical clip and places the hook over gameplay",
          render.geometry(1280, 720, "split"), ("split", 1920, 1075, 1670))
    check("portrait sources can keep the split framing", render.geometry(720, 1280, "split")[0], "split")
    check("portrait gameplay can still keep its webcam overlay", render.geometry(720, 1280, "gameplay")[0], "gameplay")
    check("the streamer crop is measured and fitted without center-cropping",
          "crop=250:180:980:35" in split
          and "scale=1080:960:force_original_aspect_ratio=decrease" in split
          and "pad=1080:960:" in split and "boxblur=14:2" in split, True)
    check("the two equal panels are stacked", "vstack=inputs=2" in split and f"y={render.SPLIT_H - 2}" in split, True)
    check("without a webcam the split layout safely fills the screen",
          "scale=1080:1920" in render._filter("split", 1920, None) and "vstack=" not in render._filter("split", 1920, None), True)
    graph_check = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                                  "testsrc2=size=1280x720:rate=10:d=0.6", "-filter_complex", split,
                                  "-map", "[v1]", "-frames:v", "3", "-f", "null", "-"],
                                 capture_output=True, text=True)
    check("the split filter graph renders without an FFmpeg error", graph_check.returncode, 0)

    # Regression: the fitted foreground must preserve the full left/right and top/bottom edges
    # for wide banners, portrait phone cams, and a square cam near the bottom-center.
    def marked_split_pixels(box):
        fx, fy, fw, fh = box
        source = (f"color=c=0x203060:s=1280x720:r=10:d=0.5,"
                  f"drawbox=x={fx}:y={fy}:w={fw}:h={fh}:color=0x4080C0:t=fill,"
                  f"drawbox=x={fx}:y={fy}:w=12:h={fh}:color=0xFF0000:t=fill,"
                  f"drawbox=x={fx + fw - 12}:y={fy}:w=12:h={fh}:color=0xFFFF00:t=fill,"
                  f"drawbox=x={fx}:y={fy}:w={fw}:h=12:color=0x00FF00:t=fill,"
                  f"drawbox=x={fx}:y={fy + fh - 12}:w={fw}:h=12:color=0x00FFFF:t=fill")
        graph = render._filter("split", render.H, box, src_w=1280, src_h=720)
        shot = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source,
                               "-filter_complex", graph, "-map", "[v1]", "-frames:v", "1",
                               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
        if shot.returncode or len(shot.stdout) != render.W * render.H * 3:
            return None
        def pixel(x, y):
            i = (y * render.W + x) * 3
            return tuple(shot.stdout[i:i + 3])
        fit = min(render.W / fw, render.SPLIT_H / fh)
        display_w, display_h = round(fw * fit), round(fh * fit)
        pad_x, pad_y = (render.W - display_w) // 2, (render.SPLIT_H - display_h) // 2
        inset = max(2, round(6 * fit))
        return {
            "left": pixel(pad_x + inset, pad_y + display_h // 2),
            "right": pixel(pad_x + display_w - inset - 1, pad_y + display_h // 2),
            "top": pixel(pad_x + display_w // 2, pad_y + inset),
            "bottom": pixel(pad_x + display_w // 2, pad_y + display_h - inset - 1),
            "game": pixel(render.W // 2, render.SPLIT_H + render.SPLIT_H // 2),
        }

    def marker_colors_visible(samples):
        left, right, top, bottom = (samples[k] for k in ("left", "right", "top", "bottom"))
        return (left[0] > 180 and left[1] < 100 and left[2] < 100
                and right[0] > 180 and right[1] > 160 and right[2] < 100
                and top[0] < 100 and top[1] > 160 and top[2] < 100
                and bottom[0] < 100 and bottom[1] > 150 and bottom[2] > 150)

    for label, box in (("wide top-left banner", [0, 0, 400, 200]),
                       ("portrait top-right phone cam", [1100, 20, 180, 320]),
                       ("square bottom-center cam", [520, 460, 240, 240])):
        samples = marked_split_pixels(box)
        check(f"{label} keeps all four camera edges visible", samples is not None and marker_colors_visible(samples), True)
        game = (samples or {}).get("game", (0, 0, 0))
        check(f"{label} still renders gameplay below the streamer",
              samples is not None and all(abs(actual - expected) < 20
                                          for actual, expected in zip(game, (32, 48, 96))), True)

    # Edges alone are not enough: a box can survive while the actual face just inside it
    # disappears in crop/scale/pad. Render face-shaped content close to all four detected
    # boundaries, then inspect real FFmpeg output for the face fill and features. Cover source
    # positions and camera shapes independently of the old marker-edge-only regression.
    def render_face_content(src_w, src_h, box):
        fx, fy, fw, fh = box
        eye_w, eye_h = max(4, fw // 18), max(4, fh // 24)
        eye_y = fy + int(fh * 0.34)
        mouth_w, mouth_h = max(8, fw // 5), max(5, fh // 24)
        mouth_x, mouth_y = fx + (fw - mouth_w) // 2, fy + int(fh * 0.68)
        source = (f"[0:v]drawbox=x={fx}:y={fy}:w={fw}:h={fh}:color=0x506070:t=fill,"
                  f"drawbox=x={fx + 2}:y={fy + 2}:w={fw - 4}:h={fh - 4}:color=0xF2A060:t=fill,"
                  f"drawbox=x={fx + int(fw * 0.32)}:y={eye_y}:w={eye_w}:h={eye_h}:color=0x301820:t=fill,"
                  f"drawbox=x={fx + int(fw * 0.68) - eye_w}:y={eye_y}:w={eye_w}:h={eye_h}:color=0x301820:t=fill,"
                  f"drawbox=x={mouth_x}:y={mouth_y}:w={mouth_w}:h={mouth_h}:color=0x301820:t=fill[v]")
        path = os.path.join(work, f"face-{src_w}x{src_h}.mp4")
        made = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                              f"color=c=0x102040:s={src_w}x{src_h}:r=25,noise=alls=40:allf=t",
                              "-filter_complex", source, "-map", "[v]", "-frames:v", FRAMES,
                              "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path],
                             capture_output=True)
        if made.returncode:
            return None
        detected = facecam.detect(path)
        if not detected:
            return None
        detected_box = [detected[k] for k in ("x", "y", "w", "h")]
        dx, dy, dw, dh = detected_box
        graph = render._filter("split", render.H, detected_box, src_w=src_w, src_h=src_h)
        shot = subprocess.run(["ffmpeg", "-v", "error", "-i", path,
                               "-filter_complex", graph, "-map", "[v1]", "-frames:v", "1",
                               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
        if shot.returncode or len(shot.stdout) != render.W * render.H * 3:
            return None
        def pixel(x, y):
            if not (0 <= x < render.W and 0 <= y < render.H):
                return (0, 0, 0)
            i = (y * render.W + x) * 3
            return tuple(shot.stdout[i:i + 3])
        fit = min(render.W / dw, render.SPLIT_H / dh)
        pad_x, pad_y = (render.W - round(dw * fit)) // 2, (render.SPLIT_H - round(dh * fit)) // 2
        def output_point(x, y):
            return round(pad_x + (x - dx) * fit), round(pad_y + (y - dy) * fit)
        face_samples = []
        for x, y in ((fx + 3, fy + fh // 2), (fx + fw - 4, fy + fh // 2),
                     (fx + fw // 2, fy + 3), (fx + fw // 2, fy + fh - 4)):
            face_samples.append(pixel(*output_point(x, y)))
        features = []
        for x, y in ((fx + int(fw * 0.32) + eye_w // 2, eye_y + eye_h // 2),
                     (fx + int(fw * 0.68) - eye_w // 2, eye_y + eye_h // 2),
                     (mouth_x + mouth_w // 2, mouth_y + mouth_h // 2)):
            features.append(pixel(*output_point(x, y)))
        gameplay = pixel(render.W // 2, render.SPLIT_H + render.SPLIT_H // 2)
        return face_samples, features, gameplay, detected

    face_cases = (("wide top-left", 1920, 1080, [0, 0, 480, 270]),
                  ("portrait top-right", 720, 1280, [500, 20, 180, 320]),
                  ("square bottom-center", 800, 800, [260, 500, 280, 280]))
    for label, src_w, src_h, box in face_cases:
        rendered_face = render_face_content(src_w, src_h, box)
        if rendered_face is None:
            check(f"{label} face content renders in the split", False, True)
            continue
        face_samples, features, gameplay, detected = rendered_face
        dx, dy, dw, dh = (detected[k] for k in ("x", "y", "w", "h"))
        check(f"{label} detected box encloses the face content, not just synthetic box edges",
              dx <= box[0] + 2 and dy <= box[1] + 2
              and dx + dw >= box[0] + box[2] - 2 and dy + dh >= box[1] + box[3] - 2, True)
        check(f"{label} face content reaches and remains visible at all four near-edge samples",
              all(r > 150 and g > 80 and r > g + 35 and g > b + 25 for r, g, b in face_samples), True)
        check(f"{label} facial features survive FFmpeg scaling and padding",
              all(r < 100 and g < 100 and b < 100 for r, g, b in features), True)
        is_face_color = gameplay[0] > 150 and gameplay[0] > gameplay[1] + 35 and gameplay[1] > gameplay[2] + 25
        check(f"{label} keeps the gameplay panel visible", max(gameplay) > 25 and not is_face_color, True)

    def sample_filter(src, graph, x, y):
        shot = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1", "-i", src,
                               "-filter_complex", graph, "-map", "[v1]", "-frames:v", "1",
                               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True)
        if shot.returncode or len(shot.stdout) != render.W * render.H * 3:
            return None
        i = (y * render.W + x) * 3
        return tuple(shot.stdout[i:i + 3])

    if head_box:
        full_head = [head_box[k] for k in ("x", "y", "w", "h")]
        dx, dy, dw, dh = full_head
        for layout in ("split", "gameplay"):
            if layout == "split":
                fit = min(render.W / dw, render.SPLIT_H / dh)
                px = round((render.W - dw * fit) / 2 + (1100 - dx) * fit)
                py = round((render.SPLIT_H - dh * fit) / 2 + (152 - dy) * fit)
            else:
                pip_h = max(2, int(round(render.PIP_W * dh / dw / 2)) * 2)
                px = round(render.W - render.PIP_MARGIN - render.PIP_W - render.PIP_BORDER
                           + (1100 - dx) * render.PIP_W / dw)
                py = round(render.PIP_MARGIN + render.PIP_BORDER + (152 - dy) * pip_h / dh)
            for label, plan in (("plain", None), ("edited", {
                    "applied": True, "beats": [], "motion": [], "style": "pro"})):
                graph = render._filter(layout, render.H, full_head, plan=plan, src_w=1280, src_h=720)
                forehead = sample_filter(headcam, graph, px, py)
                check(f"{label} {layout} export keeps the forehead above the strong nose-level edge visible",
                      forehead is not None and forehead[1] > 150
                      and forehead[1] > forehead[0] + 60 and forehead[1] > forehead[2] + 60)

    # Real exported frames, not just a filter string: the top panel is the detected orange camera;
    # the lower panel and gameplay background remain the changing game.
    split_visual = render._filter("split", render.H, detected_cam_box, src_w=1280, src_h=720)
    streamer_px = sample_filter(cam, split_visual, render.W // 2, render.H // 4)
    game_px = sample_filter(cam, split_visual, render.W // 2, render.H * 3 // 4)
    check("exported split frames put the streamer above gameplay",
          streamer_px is not None and game_px is not None
          and streamer_px[0] > streamer_px[2] + 60 and game_px[1] > game_px[0] + 20, True)

    gameplay_visual = render._filter("gameplay", render.H, detected_cam_box, src_w=1280, src_h=720)
    pip_h = max(2, int(round(render.PIP_W * detected_cam_box[3] / detected_cam_box[2] / 2)) * 2)
    pip_x = render.W - (render.PIP_W + 2 * render.PIP_BORDER) - render.PIP_MARGIN
    pip_px = sample_filter(cam, gameplay_visual,
                           pip_x + render.PIP_BORDER + render.PIP_W // 2,
                           render.PIP_MARGIN + render.PIP_BORDER + pip_h // 2)
    check("exported gameplay frames keep the detected camera in the top-right PIP",
          pip_px is not None and pip_px[0] > pip_px[2] + 60, True)

    # The clip entry point preserves the chosen split when a camera is known, and makes its
    # documented full-screen fallback explicit when it is not.
    empty_plan = {"style": "off", "sound_fx": False, "sound_active": False, "beats": [],
                  "jump_cuts": {"segments": [(0.0, 4.0)]}, "effective_dur": 4.0, "summary": {}}
    def render_stub(work_dir, src, out_dir, name, start, end, layout, fg_h, ass, **kwargs):
        return {"file": f"{name}.mp4", "cover": f"{name}.jpg", "layout": layout}
    with patch.object(render.config, "TMP_DIR", Path(work)), \
            patch.object(render, "plan_edits", return_value=empty_plan), \
            patch.object(render, "_render_in", side_effect=render_stub):
        split_result = render.render_clip(Path(cam), Path(work), "split-confirm", {
            "start": 0.0, "end": 4.0, "layout": "split", "facecam": detected_cam_box,
            "edit_style": "off", "captions": False}, [], 1280, 720)
        fallback_result = render.render_clip(Path(cam), Path(work), "split-fallback", {
            "start": 0.0, "end": 4.0, "layout": "split", "edit_style": "off", "captions": False}, [], 1280, 720)
        invalid_result = render.render_clip(Path(cam), Path(work), "split-invalid", {
            "start": 0.0, "end": 4.0, "layout": "split", "facecam": [1200, 650, 200, 100],
            "edit_style": "off", "captions": False}, [], 1280, 720)
    check("export keeps the requested split when a valid facecam is passed",
          (split_result["layout"], split_result["layout_requested"], split_result["layout_fallback"]),
          ("split", "split", ""))
    check("export explains when split must fall back because no webcam was found",
          (fallback_result["layout"], fallback_result["layout_requested"], "No webcam" in fallback_result["layout_fallback"]),
          ("crop", "split", True))
    check("an out-of-source webcam box triggers a reported fallback, not a silent full-screen render",
          (invalid_result["layout"], invalid_result["layout_requested"],
           "No webcam" in invalid_result["layout_fallback"]), ("crop", "split", True))

    # the heading must not run under the webcam picture
    pip_h = 380 * 376 / 363
    check("the heading goes below the webcam picture", render._hook_y("gameplay", 300, [0, 0, 363, 376]) > 26 + pip_h, True)
    check("another picture moves the heading with it",
          render._hook_y("gameplay", 300, [0, 0, 300, 170]) < render._hook_y("gameplay", 300, [0, 0, 363, 376]), True)
    check("without a webcam the heading stays at the top", render._hook_y("crop", 300, None), 300)
finally:
    shutil.rmtree(work, ignore_errors=True)      # the pictures are big; they must not be left behind

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
