"""Build native artifacts on the target OS (PyInstaller does not cross-compile)."""
import argparse
import hashlib
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from webcopy import __version__


def run(*arguments):
    subprocess.run([str(item) for item in arguments], cwd=ROOT, check=True)


def bundle(name, windowed=False):
    args = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--noupx',
            '--name', name, '--paths', str(ROOT), '--collect-data', 'certifi',
            '--add-data', str(ROOT / 'web') + os.pathsep + 'webcopy/ui',
            '--exclude-module', 'playwright', '--exclude-module', 'tkinter']
    if windowed:
        args += ['--windowed']
        if sys.platform == 'darwin':
            args += ['--onedir', '--osx-bundle-identifier', 'com.dovepcdiable.webcopylite']
        else:
            args += ['--onefile']
    else:
        args += ['--onefile', '--console']
    args += [str(ROOT / 'packaging/entrypoint.py')]
    run(*args)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--skip-installer', action='store_true', help='Windows: portable ZIP only')
    args = parser.parse_args()
    if sys.platform not in ('win32', 'darwin'):
        parser.error('Build on Windows or macOS; use the Python wheel on Linux.')
    release = ROOT / 'release'
    release.mkdir(exist_ok=True)
    architecture = platform.machine().lower()
    architecture = 'x86_64' if architecture in ('amd64', 'x86_64') else architecture
    system = 'windows' if sys.platform == 'win32' else 'macos'
    prefix = 'web-copy-lite-{}-{}-{}'.format(__version__, system, architecture)
    bundle('webcopy')
    cli = ROOT / 'dist' / ('webcopy.exe' if sys.platform == 'win32' else 'webcopy')
    run(sys.executable, ROOT / 'scripts/smoke_desktop.py', cli)
    bundle('WebCopyLite' if sys.platform == 'win32' else 'Web Copy Lite', windowed=True)
    if sys.platform == 'darwin':
        app = ROOT / 'dist/Web Copy Lite.app'
        info = app / 'Contents/Info.plist'
        with info.open('rb') as file:
            metadata = plistlib.load(file)
        metadata.update(CFBundleShortVersionString=__version__, CFBundleVersion=__version__, LSUIElement=True)
        with info.open('wb') as file:
            plistlib.dump(metadata, file)
        run('codesign', '--force', '--deep', '--sign', '-', app)
    artifacts = []
    if sys.platform == 'win32':
        portable = release / (prefix + '-portable.zip')
        with zipfile.ZipFile(portable, 'w', zipfile.ZIP_DEFLATED) as archive:
            for filename in ('WebCopyLite.exe', 'webcopy.exe'):
                archive.write(ROOT / 'dist' / filename, filename)
            archive.write(ROOT / 'LICENSE', 'LICENSE.txt')
        artifacts.append(portable)
        if not args.skip_installer:
            iscc = shutil.which('ISCC.exe') or r'C:\Program Files (x86)\Inno Setup 6\ISCC.exe'
            run(iscc, '/DAppVersion=' + __version__, '/DSourceDir=' + str(ROOT / 'dist'),
                '/DOutputDir=' + str(release), ROOT / 'packaging/windows.iss')
            artifacts.append(release / (prefix + '-setup.exe'))
    else:
        terminal = release / (prefix + '.tar.gz')
        with tarfile.open(terminal, 'w:gz') as archive:
            archive.add(cli, arcname='webcopy')
            archive.add(ROOT / 'LICENSE', arcname='LICENSE.txt')
        artifacts.append(terminal)
        image = release / (prefix + '.dmg')
        # Keep the Applications symlink outside the source tree: setuptools
        # source discovery must never walk through it into the whole machine.
        with tempfile.TemporaryDirectory(prefix='webcopy-dmg-') as temporary:
            staging = Path(temporary)
            run('ditto', ROOT / 'dist/Web Copy Lite.app', staging / 'Web Copy Lite.app')
            (staging / 'Applications').symlink_to('/Applications')
            run('hdiutil', 'create', '-volname', 'Web Copy Lite', '-srcfolder', staging,
                '-ov', '-format', 'UDZO', image)
        artifacts.append(image)
    manifest = release / ('SHA256SUMS-' + system + '-' + architecture + '.txt')
    manifest.write_text(''.join(hashlib.sha256(path.read_bytes()).hexdigest() + '  ' + path.name + '\n' for path in artifacts), encoding='utf-8')
    print('Built: ' + ', '.join(path.name for path in artifacts))


if __name__ == '__main__':
    main()
