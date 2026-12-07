"""Astral Age Sprint entrypoint (grader run, standard library only).

Copies the sheet of stills (keyframes.jpg, made from video.mp4 with the
exact ffmpeg commands in RULES.txt) to /output/entry.png and prints that
path. The video itself (video.mp4) was made beforehand by render_video.py
on the author's own machine; this program only hands in the sheet.
"""

import os
import shutil


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    sheet = os.path.join(here, "keyframes.jpg")
    if not os.path.isfile(sheet):
        raise SystemExit("keyframes.jpg missing: run render_video.py first")
    out = os.path.join(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"),
                       "entry.png")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    shutil.copyfile(sheet, out)
    print(out)


if __name__ == "__main__":
    main()
