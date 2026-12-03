"""Check every local catalog for missing keys and inconsistent named parameters."""

from dbvisual.i18n import LANGUAGES, catalog, check_catalogs


def main():
    errors = check_catalogs()
    for error in errors:
        print(error)
    if errors:
        raise SystemExit(1)
    print(f"Checked {len(catalog('en'))} keys in {len(LANGUAGES)} offline catalogs.")


if __name__ == "__main__":
    main()
