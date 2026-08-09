# -*- mode: python ; coding: utf-8 -*-

import sys

a = Analysis(
    ['/Users/wiame/Desktop/iartios-desk/main.py'],
    pathex=[],
    binaries=[],
    datas=[('/Users/wiame/Desktop/iartios-desk/newlogo.json', '.'), ('/Users/wiame/Desktop/iartios-desk/loading.json', '.'), ('/Users/wiame/Desktop/iartios-desk/bye.json', '.'), ('/Users/wiame/Desktop/iartios-desk/Success.json', '.'), ('/Users/wiame/Desktop/iartios-desk/succ.json', '.'), ('/Users/wiame/Desktop/iartios-desk/robot.json', '.'), ('/Users/wiame/Desktop/iartios-desk/typing.mp3', '.'), ('/Users/wiame/Desktop/iartios-desk/envoi.mp3', '.'), ('/Users/wiame/Desktop/iartios-desk/Arti.png', '.'), ('/Users/wiame/Desktop/iartios-desk/Attestation_stage.docx', '.'), ('/Users/wiame/Desktop/iartios-desk/iartios_theme.json', '.'), ('/Users/wiame/Desktop/iartios-desk/iartios_settings.json', '.'), ('/Users/wiame/Desktop/iartios-desk/assets', 'assets'), ('/Users/wiame/Desktop/iartios-desk/backend_bin', 'backend_bin')],
    # OpenCV et MediaPipe sont détectés par les hooks PyInstaller ; aucune
    # dépendance macOS ne doit être forcée dans un build Windows/Linux.
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='iArtios',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='iArtios',
)
if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='iArtios.app',
        icon='/Users/wiame/Desktop/iartios-desk/build/iArtios.iconset/icon_512x512@2x.png',
        bundle_identifier='ai.iartios.desktop.transparent-icon',
        info_plist={
            'NSMicrophoneUsageDescription': 'iArtios utilise le microphone uniquement pour transcrire vos commandes vocales.',
            'NSCameraUsageDescription': 'iArtios utilise la caméra pour suivre votre main en mode Touchless.',
        },
    )
