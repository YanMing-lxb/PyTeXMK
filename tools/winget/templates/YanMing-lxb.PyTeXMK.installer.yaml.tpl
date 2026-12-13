# yaml-language-server: $schema=https://aka.ms/winget-manifest.installer.1.28.0.schema.json

PackageIdentifier: YanMing-lxb.PyTeXMK
PackageVersion: {{PackageVersion}}
InstallerType: zip
NestedInstallerType: portable
NestedInstallerFiles:
- RelativeFilePath: pytexmk\pytexmk.exe
  PortableCommandAlias: pytexmk
Installers:
- Architecture: x64
  InstallerUrl: {{InstallerUrl}}
  InstallerSha256: {{InstallerSha256}}
ManifestType: installer
ManifestVersion: 1.28.0
ReleaseDate: {{ReleaseDate}}
