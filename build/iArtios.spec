# -*- mode: python ; coding: utf-8 -*-
import sys
import os

PROJECT_ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))


def project_path(*parts):
    return os.path.join(PROJECT_ROOT, *parts)


a = Analysis(
    [project_path('main.py')],
    pathex=[],
    binaries=[],
    datas=[
        (project_path('newlogo.json'), '.'),
        (project_path('loading.json'), '.'),
        (project_path('bye.json'), '.'),
        (project_path('Success.json'), '.'),
        (project_path('succ.json'), '.'),
        (project_path('robot.json'), '.'),
        (project_path('typing.mp3'), '.'),
        (project_path('envoi.mp3'), '.'),
        (project_path('Arti.png'), '.'),
        (project_path('Attestation_stage.docx'), '.'),
        (project_path('iartios_theme.json'), '.'),
        (project_path('iartios_settings.json'), '.'),
        (project_path('assets'), 'assets'),
        (project_path('backend_bin'), 'backend_bin'),
    ],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

_mac_icon = project_path('build', 'iArtios.iconset', 'icon_512x512@2x.png')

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
    icon=_mac_icon if sys.platform == 'darwin' else None,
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
        icon=_mac_icon,
        bundle_identifier='ai.iartios.desktop.transparent-icon',
        info_plist={
            'NSMicrophoneUsageDescription': 'iArtios utilise le microphone uniquement pour transcrire vos commandes vocales.',
            'NSCameraUsageDescription': 'iArtios utilise la caméra pour suivre votre main en mode Touchless.',
        },
    )
