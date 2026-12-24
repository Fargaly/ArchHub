"""What each speech, image and meeting program asks Windows for, and whether our own whisper build asks for nothing of
Microsoft's Visual C++ or of a compiler we would have to ship. Runs on GitHub only (speech-parts.yml).

  imports <folder> [--own]   print the DLLs each program names; --own also refuses the ones we may not or cannot ship
  compare <official> <own> <model> <recording>   same words, and the time of both
"""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

NOT_OURS_TO_SHIP = re.compile(r'(?i)^(msvcp|vcruntime|vcomp|concrt|vccorlib|mfc|atl\d|libomp|libiomp|libgomp|libstdc|libgcc|libwinpthread)')
RUNTIME = re.compile(r'(?i)^(msvcp|vcruntime|vcomp|concrt|libiomp|libomp)')


def imports(file):
    said = subprocess.run(['objdump', '-p', str(file)], capture_output=True, text=True, errors='replace', check=True).stdout
    linker = re.search(r'MajorLinkerVersion\s+(\d+)\s+MinorLinkerVersion\s+(\d+)', said)
    return sorted(set(re.findall(r'DLL Name: (\S+)', said)), key=str.lower), '.'.join(linker.groups()) if linker else '?'


def show(folder, own):
    files = sorted(file for file in folder.rglob('*') if file.suffix.lower() in ('.exe', '.dll', '.pyd'))
    if not files:
        raise SystemExit('FAIL: no program in ' + folder.name)
    beside, refused = {file.name.lower() for file in files}, []
    for file in files:
        named, linker = imports(file)
        needs = named if own else [name for name in named if RUNTIME.match(name)]
        if needs:
            print('%s (built with %s): %s' % (file.name, linker, ', '.join(
                name + (' [comes with it]' if name.lower() in beside else '') for name in needs)))
        refused += ['%s asks for %s' % (file.name, name) for name in named if NOT_OURS_TO_SHIP.match(name)]
        if own and NOT_OURS_TO_SHIP.match(file.name):
            refused.append(file.name + ' is in the folder')
    if own:
        print('OWN BUILD: ' + ('FAIL: ' + '; '.join(refused) if refused else 'PASS: nothing of Visual C++ or OpenMP is asked for'))
        return int(bool(refused))
    return 0


def heard(folder, model, recording):
    program = next(folder.rglob('whisper-cli.exe'))
    with tempfile.TemporaryDirectory() as scratch:
        stem, times = str(Path(scratch) / 'out'), []
        for _round in range(3):
            began = time.perf_counter()
            subprocess.run([str(program), '-m', model, '-f', recording, '-l', 'en', '-t', '4', '-oj', '-of', stem, '-np'],
                           check=True, capture_output=True, timeout=600)
            times.append(time.perf_counter() - began)
        rows = json.loads(Path(stem + '.json').read_text(encoding='utf-8'))['transcription']
    return ' '.join(row['text'].strip() for row in rows), sorted(times)[1]


def compare(official, own, model, recording):
    (words, before), (ours, after) = heard(official, model, recording), heard(own, model, recording)
    same = [re.sub(r'\W+', ' ', text).lower().split() for text in (words, ours)]
    print('official %.2f s, own %.2f s, %.0f%% of its time' % (before, after, 100 * after / before))
    print('WORDS: ' + ('PASS: the same' if same[0] == same[1] and same[0] else 'FAIL:\n official: %s\n own: %s' % (words, ours)))
    return int(same[0] != same[1] or not same[0])


if __name__ == '__main__':
    command, *rest = sys.argv[1:]
    raise SystemExit(show(Path(rest[0]), '--own' in rest) if command == 'imports' else
                     compare(Path(rest[0]), Path(rest[1]), rest[2], rest[3]))
