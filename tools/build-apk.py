#!/usr/bin/env python3
"""
Builds the patched, signed phone app from the original APK and this repository's web files.

    python tools/build-apk.py --base PhoneBox-0.9.24.apk --build-tools <dir with zipalign + apksigner> \
        --keystore ~/.phonebox-signing/phonebox-local.jks --password-file ~/.phonebox-signing/password.txt --out PhoneBox-0.9.24-apple.apk
    add --lite for the copy that goes into the repository: no Minecraft pictures (they are Mojang's), coloured tiles instead

The build tools are Google's Android build-tools (zipalign, apksigner; apksigner needs Java). Use the same keystore every time:
a build signed with another key cannot be installed over an existing one. See docs/PATCHING-THE-APK.md.
"""
import argparse, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
WWW = os.path.normpath(os.path.join(HERE, '..', 'android', 'app', 'src', 'main', 'assets', 'www'))


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, shell=False)
    if r.returncode:
        sys.exit(f'failed: {" ".join(map(str, cmd))}\n{r.stdout}\n{r.stderr}')
    return r.stdout


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--base', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--build-tools', required=True)
    ap.add_argument('--keystore', required=True)
    ap.add_argument('--password-file', required=True)
    ap.add_argument('--lite', action='store_true')
    a = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix='pbapk-')
    try:
        www = WWW
        if a.lite:
            www = os.path.join(tmp, 'www')
            shutil.copytree(WWW, www, ignore=shutil.ignore_patterns('mcicons'))
        raw, aligned = os.path.join(tmp, 'raw.apk'), os.path.join(tmp, 'aligned.apk')
        run([sys.executable, os.path.join(HERE, 'patch-apk.py'), a.base, www, raw])
        run([os.path.join(a.build_tools, 'zipalign.exe' if os.name == 'nt' else 'zipalign'), '-p', '-f', '4', raw, aligned])
        pw = open(a.password_file).read().strip()
        signer = os.path.join(a.build_tools, 'apksigner.bat' if os.name == 'nt' else 'apksigner')
        run([signer, 'sign', '--ks', a.keystore, '--ks-pass', 'pass:' + pw, '--out', a.out, aligned])
        run([signer, 'verify', a.out])
        print(f'built {a.out} ({os.path.getsize(a.out) // 1024} KB){" without Minecraft pictures" if a.lite else ""}')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    main()
