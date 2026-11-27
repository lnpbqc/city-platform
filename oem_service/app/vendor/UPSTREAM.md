# FasterSeg source

Source: https://github.com/cliffbb/oem-lightweight

Commit: `8b301688b870f0eb8a5b93337ca3bc90a28734c4`

Only `fasterseg_api/*.py` is included. Imports between these files were changed
to relative imports to avoid global `sys.path` changes. Architecture, layers and
forward computation are otherwise unchanged. The upstream MIT license is in
`LICENSE` beside this file.

Architecture SHA-256: `8e8a78306fb6e9852a11f504ea13511e6c94611dc174f8e3c8c5d49580a444bd`

Weights SHA-256: `7fc946103594e37da51cb8be87623acb0875059c979730564c5ea7da13507b39`
