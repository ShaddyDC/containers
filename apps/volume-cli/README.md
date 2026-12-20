# volume-cli

alpine shell with archive and encryption tools, for the cluster's `volume-cli` pod
(a read-only, non-root shell on the downloads volume).

## tools

- busybox shell tools (alpine base)
- `7zz` / `7z` (7-Zip), `zip` / `unzip`, `age` / `age-keygen`

## encrypting archives

```sh
7zz a -p -mhe=on archive.7z dir/            # AES-256, file names encrypted too
7zz a -tzip -mem=AES256 -p archive.zip dir/  # AES-256 zip, when a .zip is needed
age -p -o file.age file                       # single files and streams
```

**`zip -e` is not safe**: it uses the legacy ZipCrypto cipher, which is broken. Use 7zz for
encrypted zips.

## maintenance

the alpine base is pinned by sha256 and bumped by renovate; each bump rebuilds the image,
which upgrades the packages to the current alpine releases.
