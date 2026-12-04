import sys
import zipfile


def main() -> int:
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == "-Z1":
        with zipfile.ZipFile(args[1]) as archive:
            for name in archive.namelist():
                sys.stdout.write(name + "\n")
        return 0

    if len(args) == 3 and args[0] == "-p":
        with zipfile.ZipFile(args[1]) as archive:
            sys.stdout.buffer.write(archive.read(args[2]))
        return 0

    sys.stderr.write("unsupported unzip shim arguments: " + " ".join(args) + "\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
