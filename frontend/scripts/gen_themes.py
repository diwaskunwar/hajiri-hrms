"""Generates src/theme/themes.data.js and src/styles/themes.css (run from frontend/: python3 scripts/gen_themes.py).
Edit palettes and themes here, never the generated files."""
import json
import json
P=dict(
sage=['#eef6f3','#dcece6','#b9d9cd','#93c4b2','#6fae98','#539a83','#3f8571','#326f5e','#285a4d','#1e463c'],
dusk=['#eef3f9','#dae5f1','#b3cae3','#8aaed3','#6894c5','#5283bb','#4472a8','#385f8e','#2e4e75','#233c5b'],
lavender=['#f4f1f9','#e7e1f2','#cdc2e5','#b2a1d6','#9b86ca','#8c74c2','#7b63b0','#665293','#524277','#3e325a'],
clay=['#fbefed','#f5dcd8','#ebb8b0','#df9286','#d27264','#c65d4e','#b14d3f','#963f34','#7b342b','#5f2821'],
apricot=['#fdf2ea','#f9e2d0','#f2c3a1','#eaa26f','#e38747','#dc7530','#c66425','#a3521e','#82421a','#633214'],
honey=['#fdf6e7','#f9ebc8','#f2d68f','#eabf57','#e2ab31','#d69a1c','#b98314','#966911','#77530f','#5a3f0b'],
leaf=['#eef7ef','#d9eedb','#b2dcb6','#88c98f','#66b96f','#50ae5a','#43974c','#387d40','#2d6434','#224c28'],
lagoon=['#ecf7f8','#d3edef','#a6dadf','#76c5cc','#4fb2bb','#38a5af','#2b8f99','#21747c','#1a5c62','#13454a'],
rose=['#fbf0f3','#f5dde4','#eab9c8','#de93aa','#d47391','#cd5f82','#b74e71','#99405e','#7c344c','#5f283a'],
cocoa=['#f7f1ec','#ecdfd4','#d9bfaa','#c49e7f','#b1825c','#a37048','#8e5f3c','#764e32','#5f3f29','#48301f'],
hydro=['#d6fbe5','#a7f3cb','#6ee7a8','#4ade80','#22c55e','#16a34a','#15803d','#12773a','#166534','#14532d'],
ink=['#eef2ff','#dfe5f7','#bcc8ec','#93a5dc','#6d82c9','#5470bf','#3f5aa8','#2f4687','#233566','#172445'],
stone=['#f7f6f3','#efede8','#e5e2db','#d6d2c9','#bdb8ad','#8f8a80','#6b675f','#55524b','#36342f','#1f1e1b'],
coolgray=['#f4f6f8','#eaeef2','#dfe4ea','#ced5dd','#b4bdc8','#868f9c','#606a78','#4b5562','#2f3640','#1a1f26'],
mauve=['#f7f5f8','#eeebf1','#e3dfe8','#d3cdda','#b9b2c3','#8c8597','#686273','#534e5d','#35313c','#1f1c24'],
blush=['#f9f6f5','#f1ecea','#e7e0de','#d9cfcc','#c0b4b0','#938682','#6f635f','#59504c','#3a3331','#221e1d'],
night=['#e6ebe9','#c0c9c6','#97a29f','#7a8582','#36403e','#283130','#1d2524','#151b1a','#101514','#0b0f0e'],
navy=['#e4e9f0','#bec7d3','#95a1b1','#788496','#353f4d','#27303c','#1c232d','#141a22','#0f141a','#0a0e13'],
plum=['#ebe6ef','#c8c0d0','#a198ad','#837a90','#3d3646','#2e2836','#221e29','#19161f','#131118','#0d0b10'],
umber=['#ece8e4','#cbc3bc','#a59b92','#877d74','#3f3833','#302a26','#241f1c','#1a1715','#141210','#0e0c0b'],
wine=['#efe7e9','#cfc1c5','#ab999e','#8d7b80','#433539','#33272b','#261d20','#1c1518','#151012','#0f0b0c'],
carbon=['#e8ecef','#c2c8cf','#9aa2ad','#868d9a','#333944','#232b38','#181e29','#0b0f17','#080c13','#05080d'],
black=['#ffffff','#e0e0e0','#b8b8b8','#999999','#3a3a3a','#262626','#1a1a1a','#0d0d0d','#080808','#000000'],
)
P.update(dict(
violet=['#f3f0ff','#e4ddff','#c7b9fb','#a893f5','#8d70ee','#7c5ae8','#6b46d9','#5838b6','#462d91','#33216b'],
graphite=['#f4f4f5','#e4e4e7','#d4d4d8','#a1a1aa','#71717a','#52525b','#3f3f46','#18181b','#111113','#09090b'],
coral=['#fff4ed','#ffe6d5','#fecaa8','#fda872','#fb8a47','#f97326','#e0601a','#c2410c','#9a3412','#7c2d12'],
indigonight=['#e7e6f3','#c3c1dc','#9b98bf','#7e7ba3','#3a3760','#2b2850','#201d40','#171433','#110f28','#0b091c'],
))
W='#ffffff'
TILES={'sage': ['#efe8cf', '#d5e8df', '#e6dfd2', '#dbe6c9', '#f1dccb'], 'indigo': ['#f3efc0', '#cfe6ea', '#ded3f7', '#d2e3cd', '#fbe1cd'], 'graphite': ['#f7e7a1', '#ececea', '#e2e4e8', '#f3eedf', '#dfe7e2'], 'ocean': ['#d9e8f7', '#d3eef0', '#e3e5f7', '#e1f0e6', '#f4ecd8'], 'coral': ['#fde0cc', '#d5eef2', '#f9e9c9', '#e5ddf5', '#dcefd9'], 'rhododendron': ['#f8dce4', '#efe1f1', '#fbe6d6', '#e0ecdf', '#f3eccd'], 'classic': ['#d9f5e3', '#d6ecf6', '#ece4fa', '#fdf0c8', '#fde3d3'], 'carbon': ['#dfe6ef', '#e6e9ee', '#dbe8ea', '#e9e4f1', '#efe9dc']}
def side(bg,fg,muted,abg,afg,chip,hover='rgba(255,255,255,.07)',line='rgba(255,255,255,.08)'):
    return dict(bg=bg,fg=fg,muted=muted,activeBg=abg,activeFg=afg,chip=chip,hover=hover,line=line)
def lside(bg,fg,muted,abg,chip,afg='#ffffff'):
    return side(bg,fg,muted,abg,afg,chip,hover='rgba(20,20,30,.05)',line='rgba(20,20,30,.08)')
T=[
 dict(k='sage',label='Sage & Sand',desc='Calm green, warm sand, light sidebar.',brand='sage',shade=(7,7),gray='stone',dark='night',canvas='#f3f1ea',surface='#fffefb',
      sideL=lside('#fffefb','#2b2a26','#6b675f','#326f5e','#eef6f3'),sideD=side('#121817','#e6ebe9','#97a29f','#6fae98','#0b0f0e','rgba(255,255,255,.06)'),
      heroL='linear-gradient(125deg, #1e463c 0%, #2f6a5a 55%, #4f8f7a 100%)',heroD='linear-gradient(125deg, #12302a 0%, #1e463c 60%, #285a4d 100%)',glow='rgba(214,190,120,.35)'),
 dict(k='indigo',label='Midnight Indigo',desc='Deep indigo sidebar and header, bright cards.',brand='violet',gray='coolgray',dark='indigonight',canvas='#eef0f7',surface='#ffffff',
      sideL=side('#1b1546','#ece9ff','#a9a3da','#ffffff','#2a1f6e','rgba(255,255,255,.09)'),sideD=side('#110e2b','#ece9ff','#a9a3da','#c7b9fb','#170f40','rgba(255,255,255,.07)'),
      heroL='linear-gradient(120deg, #22195a 0%, #3b2287 55%, #2d3a8c 100%)',heroD='linear-gradient(120deg, #171236 0%, #2a1a63 60%, #202a66 100%)',glow='rgba(140,120,255,.45)'),
 dict(k='graphite',label='Graphite & Sun',desc='Black sidebar, white pages, sunflower highlights.',brand='graphite',gray='graphite',dark='black',canvas='#f4f4f2',surface='#ffffff',shade=(7,2),
      sideL=side('#0c0c0f','#e4e4e7','#8b8b94','#f5c518','#111111','rgba(255,255,255,.07)'),sideD=side('#060608','#e4e4e7','#8b8b94','#f5c518','#111111','rgba(255,255,255,.06)'),
      heroL='linear-gradient(125deg, #111114 0%, #232327 60%, #2f2b1c 100%)',heroD='linear-gradient(125deg, #0b0b0d 0%, #1a1a1d 60%, #29251a 100%)',glow='rgba(245,197,24,.35)'),
 dict(k='ocean',label='Calm Ocean',desc='Quiet blues, light sidebar, sea-blue header.',brand='dusk',gray='coolgray',dark='navy',canvas='#edf2f8',surface='#ffffff',
      sideL=lside('#ffffff','#1f2a37','#5f6b7a','#385f8e','#eef3f9'),sideD=side('#0f141a','#e4e9f0','#95a1b1','#8aaed3','#0a0e13','rgba(255,255,255,.06)'),
      heroL='linear-gradient(120deg, #1d3f6b 0%, #2f5f93 50%, #24838d 100%)',heroD='linear-gradient(120deg, #13253d 0%, #1d3f6b 55%, #1a5c62 100%)',glow='rgba(118,197,204,.4)'),
 dict(k='coral',label='Coral Sunrise',desc='Cream pages, soft peach header, coral buttons.',brand='coral',shade=(7,7),gray='stone',dark='umber',canvas='#faf5ee',surface='#fffdf9',
      sideL=lside('#fffdf9','#2b2420','#6f635f','#c2410c','#fff4ed'),sideD=side('#16110e','#ece8e4','#a59b92','#fb8a47','#140b05','rgba(255,255,255,.06)'),
      heroL='linear-gradient(120deg, #ffdcc4 0%, #fdeedd 45%, #d4eef2 100%)',heroD='linear-gradient(120deg, #3a2418 0%, #2a1e18 50%, #173236 100%)',heroDarkText=True,glow='rgba(255,255,255,.7)'),
 dict(k='rhododendron',label='Rhododendron',desc="Rose and plum, after Nepal's national flower.",brand='rose',gray='blush',dark='wine',canvas='#f8f3f3',surface='#fffdfd',
      sideL=lside('#fffdfd','#2e2326','#6f635f','#99405e','#fbf0f3'),sideD=side('#151012','#efe7e9','#ab999e','#de93aa','#1c0d13','rgba(255,255,255,.06)'),
      heroL='linear-gradient(125deg, #5f283a 0%, #99405e 55%, #b4675a 100%)',heroD='linear-gradient(125deg, #3a1823 0%, #5f283a 60%, #6b3a33 100%)',glow='rgba(255,190,170,.35)'),
 dict(k='classic',label='Classic Hajiri',desc='The original bright green and cool greys.',brand='hydro',gray='coolgray',dark='carbon',canvas='#f3f5f7',surface='#ffffff',
      sideL=lside('#ffffff','#1a1f26','#606a78','#12773a','#e9faf0'),sideD=side('#0b0f17','#e8ecef','#9aa2ad','#4ade80','#05080d','rgba(255,255,255,.06)'),
      heroL='linear-gradient(120deg, #0f5c2e 0%, #12773a 50%, #0e6f86 100%)',heroD='linear-gradient(120deg, #08311a 0%, #0f5c2e 55%, #0b4a5a 100%)',glow='rgba(110,231,168,.35)'),
 dict(k='carbon',label='Carbon',desc='Classic dark: charcoal everywhere, blue highlights.',brand='dusk',gray='coolgray',dark='carbon',canvas='#e9ecf0',surface='#ffffff',prefers='dark',
      sideL=side('#151a22','#e4e9f0','#95a1b1','#4472a8','#ffffff','rgba(255,255,255,.07)'),sideD=side('#080c13','#e4e9f0','#95a1b1','#5283bb','#ffffff','rgba(255,255,255,.06)'),
      heroL='linear-gradient(125deg, #1a202b 0%, #2b3442 100%)',heroD='linear-gradient(125deg, #10151e 0%, #1c2431 100%)',glow='rgba(104,148,197,.35)'),
 dict(k='contrast',label='High contrast',desc='Strong edges and dark text. Easiest to read.',brand='ink',gray='stone',dark='black',canvas='#ffffff',surface='#ffffff',contrast=True,
      sideL=lside('#ffffff','#000000','#36342f','#172445','#eef2ff'),sideD=side('#000000','#ffffff','#e0e0e0','#bcc8ec','#000000','rgba(255,255,255,.12)'),
      heroL='linear-gradient(125deg, #172445 0%, #172445 100%)',heroD='linear-gradient(125deg, #0d0d0d 0%, #0d0d0d 100%)',glow='rgba(0,0,0,0)'),
]
js=["/* Theme palettes and the list of themes (generated; see theme.js and themes.css). */",'export const PALETTES = {']
for k,v in P.items(): js.append(f"  {k}: {json.dumps(v)},")
js.append('};\n'); js.append('export const THEMES = {')
for t in T:
    extra = (f", primaryShade: {{ light: {t['shade'][0]}, dark: {t['shade'][1]} }}" if t.get('shade') else '') + (f", prefers: '{t['prefers']}'" if t.get('prefers') else '')
    sw = [t['sideL']['bg'], t['heroL'], P[t['brand']][7], t['canvas']]
    js.append(f"  {t['k']}: {{ label: {json.dumps(t['label'])}, description: {json.dumps(t['desc'])}, brand: '{t['brand']}', gray: '{t['gray']}', dark: '{t['dark']}'{extra},\n    preview: {json.dumps(dict(side=t['sideL']['bg'],sideActive=t['sideL']['activeBg'],hero=t['heroL'],canvas=t['canvas'],sideDark=t['sideD']['bg'],heroDark=t['heroD'],tiles=TILES.get(t['k'],['#ffffff']*5)[:3]))} }},")
js.append('};')
open('src/theme/themes.data.js','w').write('\n'.join(js)+'\n')

def rgba(h,a):
    h=h.lstrip('#'); return f"rgba({int(h[0:2],16)}, {int(h[2:4],16)}, {int(h[4:6],16)}, {a})"
css=['/*',' * Theme tokens, generated by frontend/scripts/gen_themes.py (edit the script, not this file).',' * One block per theme (html[data-hj-theme]) and its dark version. Brand and status colours come from Mantine',' * variables, so they follow the theme. Pastel tiles are shared: soft yellow, teal, lavender, sage and peach.',' */',
':root {','  --hj-hydro: var(--mantine-primary-color-filled);','  --hj-hydro-soft: var(--mantine-primary-color-light);','  --hj-on-hydro: var(--mantine-primary-color-contrast);',
'  --hj-ok: var(--mantine-color-green-8);','  --hj-warn: var(--mantine-color-orange-8);','  --hj-bad: var(--mantine-color-red-8);','  --hj-info: var(--mantine-color-blue-8);','  --hj-idle: var(--mantine-color-gray-6);',
'  --hj-mono: "JetBrains Mono Variable", "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;',
'  --hj-tile-1: #f3efc0; --hj-tile-2: #cfe6ea; --hj-tile-3: #ded3f7; --hj-tile-4: #d2e3cd; --hj-tile-5: #fbe1cd;','  --hj-tile-ink: #1b1a17; --hj-tile-muted: rgba(27, 26, 23, 0.72); --hj-tile-chip: rgba(27, 26, 23, 0.08);','}',
"[data-mantine-color-scheme='dark'] {",'  --hj-ok: var(--mantine-color-green-3);','  --hj-warn: var(--mantine-color-orange-3);','  --hj-bad: var(--mantine-color-red-3);','  --hj-info: var(--mantine-color-blue-3);','  --hj-idle: var(--mantine-color-dark-2);',
'  --hj-tile-1: #34321c; --hj-tile-2: #19313a; --hj-tile-3: #2b2547; --hj-tile-4: #20321f; --hj-tile-5: #3a2a1f;','  --hj-tile-ink: #f4f2ea; --hj-tile-muted: rgba(244, 242, 234, 0.75); --hj-tile-chip: rgba(255, 255, 255, 0.09);','}']
DEF_DARK = ', :root:not([data-hj-theme])[data-mantine-color-scheme="dark"]'
def sidevars(s):
    return [f"  --hj-side-bg: {s['bg']};", f"  --hj-side-fg: {s['fg']};", f"  --hj-side-muted: {s['muted']};", f"  --hj-side-hover: {s['hover']};",
            f"  --hj-side-active-bg: {s['activeBg']};", f"  --hj-side-active-fg: {s['activeFg']};", f"  --hj-side-chip: {s['chip']};", f"  --hj-side-line: {s['line']};"]
for t in T:
    G=P[t['gray']]; D=P[t['dark']]; ink=G[9]; hc=t.get('contrast',False); surf=t['surface']
    css.append(f"\n/* {t['label']} */")
    css.append((":root, " if t['k']=='sage' else "")+f"html[data-hj-theme='{t['k']}'] {{")
    css += [f"  --hj-canvas: {t['canvas']};", f"  --hj-surface: {surf};", f"  --hj-raised: {G[0]};",
            f"  --hj-line: {rgba(ink, .32 if hc else .12)};", f"  --hj-line-soft: {rgba(ink, .2 if hc else .07)};", f"  --hj-line-strong: {rgba(ink, .55 if hc else .22)};",
            f"  --hj-muted: {G[8] if hc else G[7]};", "  --mantine-color-dimmed: " + (G[8] if hc else G[7]) + ";",
            f"  --hj-glass: {rgba(surf, 1 if hc else .78)};", f"  --hj-glass-strong: {rgba(surf, 1 if hc else .92)};", f"  --hj-glass-line: {rgba(ink, .3 if hc else .08)};",
            f"  --hj-hero: {t['heroL']};", f"  --hj-hero-glow: {t['glow']};"]
    if t.get('heroDarkText'):
        css += ["  --hj-hero-fg: #2b2420;", "  --hj-hero-muted: rgba(43, 36, 32, 0.78);", "  --hj-hero-tab: rgba(43, 36, 32, 0.06);", "  --hj-hero-tab-line: rgba(43, 36, 32, 0.12);",
                f"  --hj-hero-tab-active-bg: {P[t['brand']][7]};", "  --hj-hero-tab-active-fg: #ffffff;", "  --hj-hero-dots: rgba(43, 36, 32, 0.10);"]
    else:
        css += ["  --hj-hero-fg: #ffffff;", "  --hj-hero-muted: rgba(255, 255, 255, 0.84);", "  --hj-hero-tab: rgba(255, 255, 255, 0.08);", "  --hj-hero-tab-line: rgba(255, 255, 255, 0.16);",
                "  --hj-hero-tab-active-bg: #ffffff;", f"  --hj-hero-tab-active-fg: {('#111111' if t['k']=='graphite' else P[t['brand']][8])};", "  --hj-hero-dots: rgba(255, 255, 255, 0.10);"]
    if hc: css += ["  --hj-tile-1: #ffffff; --hj-tile-2: #ffffff; --hj-tile-3: #ffffff; --hj-tile-4: #ffffff; --hj-tile-5: #ffffff;"]
    elif t['k'] in TILES: css += ['  ' + ' '.join(f'--hj-tile-{i+1}: {c};' for i, c in enumerate(TILES[t['k']]))]
    css += sidevars(t['sideL'])
    css.append("}")
    css.append(f"html[data-hj-theme='{t['k']}'][data-mantine-color-scheme='dark']"+(DEF_DARK if t['k']=='sage' else '')+" {")
    css += [f"  --hj-canvas: {D[8]};", f"  --hj-surface: {D[7]};", f"  --hj-raised: {D[6]};",
            f"  --hj-line: {rgba(D[0], .34 if hc else .12)};", f"  --hj-line-soft: {rgba(D[0], .2 if hc else .07)};", f"  --hj-line-strong: {rgba(D[0], .55 if hc else .22)};",
            f"  --hj-muted: {D[1]};", f"  --mantine-color-dimmed: {D[1]};",
            f"  --hj-glass: {rgba(D[7], 1 if hc else .8)};", f"  --hj-glass-strong: {rgba(D[7], 1 if hc else .94)};", f"  --hj-glass-line: {rgba(D[0], .3 if hc else .08)};",
            f"  --hj-hero: {t['heroD']};", "  --hj-hero-fg: #ffffff;", "  --hj-hero-muted: rgba(255, 255, 255, 0.82);", "  --hj-hero-tab: rgba(255, 255, 255, 0.07);",
            "  --hj-hero-tab-line: rgba(255, 255, 255, 0.14);", "  --hj-hero-tab-active-bg: #ffffff;", f"  --hj-hero-tab-active-fg: {('#111111' if t['k']=='graphite' else P[t['brand']][8])};", "  --hj-hero-dots: rgba(255, 255, 255, 0.08);"]
    # Dark tiles are set in every theme's dark block: the light block above (same theme) would otherwise win.
    if hc: css += ["  --hj-tile-1: #000000; --hj-tile-2: #000000; --hj-tile-3: #000000; --hj-tile-4: #000000; --hj-tile-5: #000000;"]
    else: css += ["  --hj-tile-1: #34321c; --hj-tile-2: #19313a; --hj-tile-3: #2b2547; --hj-tile-4: #20321f; --hj-tile-5: #3a2a1f;"]
    css += ["  --hj-tile-ink: #f4f2ea; --hj-tile-muted: rgba(244, 242, 234, 0.78); --hj-tile-chip: rgba(255, 255, 255, 0.1);"]
    css += sidevars(t['sideD'])
    css.append("}")
open('src/styles/themes.css','w').write('\n'.join(css)+'\n')
print(len(T),'themes')
