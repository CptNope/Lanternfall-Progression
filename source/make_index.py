# Python twin of serve.ps1's Get-ArtIndex, for the static GitHub Pages copy
import json, os, re, sys
P = sys.argv[1]; A = os.path.join(P, 'assets')
files = sorted(os.path.relpath(os.path.join(r, f), A).replace('\\', '/') for r, _, fs in os.walk(A) for f in fs if f.endswith('.png'))
fs = set(files); anims = {}
strips = [os.path.relpath(os.path.join(r, f), A).replace('\\', '/') for r, _, ff in os.walk(A) for f in ff if f.endswith('.json') and ('/anim/' in os.path.join(r, f).replace('\\', '/') or f.endswith('-anim.json'))]
strips.sort(key=lambda r: (1 if '/anim/' in r else 0, os.path.basename(r)))
for rel in strips:
    png = rel[:-5] + '.png'
    if png not in fs: continue
    cat = {'monsters': 'mon', 'props': 'prop', 'deep': 'deep'}.get(rel.split('/')[1])
    if not cat: continue
    name = re.sub(r'_v\d+$', '', re.sub(r'-anim$', '', os.path.basename(rel)[:-5]))
    anims[f'{cat}_{name}'] = {'file': png, 'frames': json.load(open(os.path.join(A, rel))).get('frames', 3)}
audio = sorted(f[:-4] for f in os.listdir(os.path.join(P, 'audio')) if f.endswith('.mp3'))
open(os.path.join(P, 'art-index.js'), 'w').write('window.ART_INDEX = ' + json.dumps({'files': files, 'anims': anims, 'audio': audio}, separators=(',', ':')) + ';\n')
print(len(files), 'pictures,', len(anims), 'animations,', len(audio), 'sounds')
