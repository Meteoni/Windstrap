# Preparing a Windstrap release

The Git source tree contains the build scripts, public example, and tests. Dependency caches, generated bundles, local handoff files, screenshots other than the README's in `docs/screenshots`, and reference mod copies stay in the development workspace.

## Source release

1. Review the staged file list and commit metadata, including the email address that will appear in public history.
2. Build from the candidate revision using the [source build instructions](README.md#build-windstrap-from-source). Run the [test scripts](README.md#test-windstrap) from that checkout, including `check-mods.py` after moving to another Windhawk release.
3. When ready to publish, choose the version and tag the tested commit. GitHub generates the source ZIP and tarball from that tag. [GitHub releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)

## Portable binary release

1. Use a fresh distribution directory. The ZIP should contain the top-level `Windstrap.exe` and its companion `app/` folder, including `app/licenses/`. Include the package’s SHA-256 alongside the download. Keep the local `data/` folder, SDK, dependency cache, and local mod bundles out of the release asset.
2. Review the Windows App SDK and MSVC files in that exact package against the applicable redistribution terms. The current build stages files from the Windows App SDK runtime package without its AI libraries. The package’s included license and notices identify the terms for that payload. [Third-party notices](THIRD-PARTY.md)
3. Confirm the terms for redistributing `msdia140_windhawk.dll` and `symsrv_windhawk.dll`. They come from the Windhawk release, whose source tree doesn't state them. Generated apps include them too.
4. Offer the corresponding source for the tagged Windstrap binaries and the exact Windhawk parser and engine builds alongside the download. Record the Windhawk version and revision, build scripts, and `src/engine/windhawk-engine.patch`. See section 6 of the [GPL-3.0 license](LICENSE).
5. Run the extracted ZIP on Windows 11 x64 without a separately installed Windows App Runtime, Windhawk, or Visual Studio. Confirm the Bundler opens and previews settings before compiler setup. Select a compatible portable compiler, bundle `examples/combined-demo.json`, and verify that its generated app opens Settings from the module's tray menu and applies a change. Also try one mod that targets Explorer.

The public demos use the repository’s own fixtures. Any separate release of Desktop Tools or other prebuilt mod bundles needs the applicable mod licenses and notices. The local Virtual Desktop Helper 2.5.0 copy requires confirmation for its exact source.
