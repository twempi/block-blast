# Built by blockblast.py on start: nix build --impure -f ui
{ pkgs ? import (builtins.getFlake "nixpkgs") { } }:
with pkgs;
rustPlatform.buildRustPackage {
  pname = "blockblast-ui";
  version = "0.1.0";
  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [ ./Cargo.toml ./Cargo.lock ./src ];
  };
  cargoLock.lockFile = ./Cargo.lock;
  # winit and glutin dlopen these at runtime; add them after fixup's rpath shrinking
  postFixup = ''
    patchelf --add-rpath ${lib.makeLibraryPath [ libGL libxkbcommon wayland libx11 libxcursor libxi libxrandr ]} $out/bin/blockblast-ui
  '';
}
