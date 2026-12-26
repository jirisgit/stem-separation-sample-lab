"""Command line: python -m stemsplit [app | split | detect | instruments]"""
import argparse
import sys
import tempfile
from pathlib import Path

from .instruments import FAMILIES, label, parse


def _bar(frac, eta=None):
    left = f"  about {eta / 60:.0f} min left" if eta and eta > 60 else ""
    print(f"\r  {frac:4.0%}{left}          ", end="" if frac < 1 else "\n", flush=True)


def main():
    p = argparse.ArgumentParser(prog="stemsplit", description=__doc__)
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("app", help="open the app in the browser (default)")
    a.add_argument("--port", type=int, default=5188)
    a.add_argument("--no-browser", action="store_true")
    s = sub.add_parser("split", help="separate a video or audio file")
    s.add_argument("input", type=Path)
    s.add_argument("-s", "--stems", nargs="+", required=True, help="e.g. flute piano")
    s.add_argument("-o", "--out", type=Path, help="output folder (default: '<input> stems')")
    s.add_argument("-q", "--quality", choices=["fast", "best"], default="fast")
    s.add_argument("--start", type=float, help="seconds")
    s.add_argument("--end", type=float, help="seconds")
    s.add_argument("--video", action="store_true",
                   help="also write MP4s: one with only the stems, one without them")
    d = sub.add_parser("detect", help="list the instruments heard in a file")
    d.add_argument("input", type=Path)
    sub.add_parser("instruments", help="list everything that can be separated")
    args = p.parse_args()

    if args.cmd == "instruments":
        for fam, stems in FAMILIES:
            print(f"{fam}: {', '.join(label(x) for x in stems)}")
        return
    if args.cmd in (None, "app"):
        from .server import run
        run(getattr(args, "port", 5188), not getattr(args, "no_browser", False))
        return

    from . import media, separate as sep
    if not args.input.is_file():
        sys.exit(f"File not found: {args.input}")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            mix = Path(tmp) / "mix.wav"
            if args.cmd == "detect":
                media.extract_audio(args.input, mix)
                levels = sep.detect(mix, _bar)
                for stem, db in levels.items():
                    print(f"  {label(stem):22} {db:6.1f} dB")
                return
            stems = parse(args.stems)
            out = args.out or args.input.with_name(args.input.stem + " stems")
            out.mkdir(parents=True, exist_ok=True)
            media.extract_audio(args.input, mix, args.start, args.end)
            sep.separate(mix, out, stems, args.quality, _bar)
            sep.write_rest(mix, out, stems)
            if args.video and media.probe(args.input)["video"]:
                only = Path(tmp) / "only.wav"
                sep.mixdown([(out / f"{x}.wav", 1.0) for x in sep.without_overlaps(stems)], only)
                media.replace_audio(args.input, only, out / "video - only stems.mp4", args.start, args.end)
                media.replace_audio(args.input, out / "rest.wav", out / "video - without stems.mp4",
                                    args.start, args.end)
            print(f"Saved in {out}")
    except (media.MediaError, ValueError, FileNotFoundError) as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        sys.exit("\nStopped.")


if __name__ == "__main__":
    main()
