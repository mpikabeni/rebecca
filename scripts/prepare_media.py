"""Prépare un fichier vidéo local que vous possédez ou êtes autorisé à redistribuer.

Exemples :
  python scripts/prepare_media.py "episode.mkv" --output "episode.mp4" --thumbnail "cover.jpg"
  python scripts/prepare_media.py "episode.mkv" --subtitle "episode.fr.srt" --output "episode.mp4"

Nécessite FFmpeg et ffprobe installés et accessibles dans PATH.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


def run(command: list[str]) -> None:
    result = subprocess.run(command, text=True)
    if result.returncode:
        raise RuntimeError(f"Commande échouée ({result.returncode}) : {' '.join(command)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Vidéo locale autorisée")
    parser.add_argument("--output", type=Path, help="Fichier MP4 de sortie")
    parser.add_argument("--subtitle", type=Path, help="Sous-titre SRT/ASS à intégrer (facultatif)")
    parser.add_argument("--thumbnail", type=Path, help="Image JPEG de miniature à créer")
    args = parser.parse_args()

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        print("FFmpeg/ffprobe introuvable. Installe FFmpeg et ajoute-le au PATH.", file=sys.stderr)
        return 2
    if not args.input.is_file():
        parser.error(f"Vidéo introuvable : {args.input}")
    if args.subtitle and not args.subtitle.is_file():
        parser.error(f"Sous-titre introuvable : {args.subtitle}")

    output = args.output or args.input.with_suffix(".mp4")
    output.parent.mkdir(parents=True, exist_ok=True)
    command = ["ffmpeg", "-y", "-i", str(args.input)]
    if args.subtitle:
        command += ["-i", str(args.subtitle), "-map", "0:v:0", "-map", "0:a?", "-map", "1:0"]
        command += ["-c:v", "libx264", "-preset", "medium", "-crf", "23", "-c:a", "aac", "-b:a", "192k", "-c:s", "mov_text"]
    else:
        command += ["-map", "0:v:0", "-map", "0:a?", "-c:v", "libx264", "-preset", "medium", "-crf", "23", "-c:a", "aac", "-b:a", "192k"]
    command += ["-movflags", "+faststart", str(output)]
    run(command)

    if args.thumbnail:
        args.thumbnail.parent.mkdir(parents=True, exist_ok=True)
        run(["ffmpeg", "-y", "-ss", "00:00:30", "-i", str(output), "-frames:v", "1", "-vf", "scale=320:-2", str(args.thumbnail)])

    print(f"Vidéo prête : {output}")
    if args.thumbnail:
        print(f"Miniature créée : {args.thumbnail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
