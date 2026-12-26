"""python -m samplelab [--port 5189] [--no-browser]"""
import argparse

from .server import run

p = argparse.ArgumentParser(prog="samplelab", description="Cut, clean, name and organise samples.")
p.add_argument("--port", type=int, default=5189)
p.add_argument("--no-browser", action="store_true")
a = p.parse_args()
run(a.port, not a.no_browser)
