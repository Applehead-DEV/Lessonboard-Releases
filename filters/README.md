# Browser filter data

These three data files contain readable WebKit content-blocking rules compressed with gzip. They come from [bnema/ublock-webkit-filters, release v2026.12.12](https://github.com/bnema/ublock-webkit-filters/releases/tag/v2026.12.12), generated on 12 December 2026. The converter translated supported rules to JSON and omitted unsupported syntax. Lessonboard compressed the individual JSON files on the same date without editing the rules. The data does not include the uBlock Origin extension.

## Attribution and terms

| File | Source and authors | WebKit rules | Rules skipped by converter |
|---|---|---:|---:|
| `easylist.json.gz` | [The EasyList authors](https://easylist.to/) · [EasyList source](https://easylist.to/easylist/easylist.txt) | 135,355 | 1,886 |
| `ublock-filters.json.gz` | [uBlock Origin uAssets contributors](https://github.com/uBlockOrigin/uAssets) · [uBlock filters](https://ublockorigin.github.io/uAssets/filters/filters.txt) | 2,229 | 3,883 |
| `ublock-privacy.json.gz` | [uBlock Origin uAssets contributors](https://github.com/uBlockOrigin/uAssets) · [uBlock privacy filters](https://ublockorigin.github.io/uAssets/filters/privacy.txt) | 1,080 | 869 |

- [EasyList terms](https://easylist.to/pages/licence.html) allow either [GNU GPL version 3](GPL-3.0.txt) or later, or [Creative Commons Attribution-ShareAlike 3.0 Unported](CC-BY-SA-3.0.txt) or later. This collection uses the GPL option.
- Both uAssets lists carry the [uAssets license](https://github.com/uBlockOrigin/uAssets/blob/master/LICENSE), [GNU GPL version 3](GPL-3.0.txt). The [converter](https://github.com/bnema/ublock-webkit-filters) also uses [GPL version 3](https://github.com/bnema/ublock-webkit-filters/blob/main/LICENSE). Keep the editable JSON and notices available with any compiled versions. The GPL-covered material is provided without warranty.

## Reproduce and check this snapshot

The source links in the table track ongoing edits. To recreate this exact selection, run the following in the repository’s `filters` directory with GNU gzip 1.13, curl and GNU coreutils. The commands download the pinned upstream files into a temporary directory and verify their hashes before replacing the compressed data. The application itself does not need these tools to read the files.

```sh
set -eu
release=https://github.com/bnema/ublock-webkit-filters/releases/download/v2026.12.12
work=$(mktemp -d)
cp upstream.sha256 "$work/"
for name in manifest easylist ublock-filters ublock-privacy
do
    curl -fsSL "$release/$name.json" -o "$work/$name.json"
done
(cd "$work" && sha256sum -c upstream.sha256)
for name in easylist ublock-filters ublock-privacy
do
    gzip -n -9 -c "$work/$name.json" > "$name.json.gz"
done
sha256sum -c filters.sha256
```

[Upstream checksums](upstream.sha256) cover the original release files and manifest. [Local checksums](filters.sha256) cover the three gzip files. The `-n` option omits filenames and timestamps. For an update, review the new release, list terms, rule counts and upstream checksums before refreshing these files. Rebuild any compiled WebKit filters from the same data and test them with the target WebKit version.

The optional fast path in `prebuilt/` contains the same three lists compiled with WebKitGTK 2.52.6 on x86-64 Linux. To regenerate, use an empty WebKit `UserContentFilterStore` and call `save_from_file` on the decompressed JSON for each name in `browserfilters.LISTS`, using the name as its identifier. After each asynchronous save completes, run `gzip -n -6 -c "ContentRuleList-$name" > "prebuilt/ContentRuleList-$name.gz"` from the store directory with the output folder present. Update the cache directory version in `browserfilters.py` when updating these rules.
