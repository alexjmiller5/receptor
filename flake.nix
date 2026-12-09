{
  description = "Receptor signed macOS release";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-26.05-darwin";

  outputs = { self, nixpkgs }:
    let
      systems = [ "aarch64-darwin" "x86_64-darwin" ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
    in {
      packages = forAllSystems (system:
        let pkgs = nixpkgs.legacyPackages.${system};
        in rec {
          receptor = pkgs.callPackage ./nix/package.nix { };
          notes-intake = pkgs.writeShellApplication {
            name = "notes-intake";
            text = ''
              export PYTHONPATH=${./src}
              exec ${pkgs.python313}/bin/python3 -m notes_intake.main "$@"
            '';
          };
          default = receptor;
        });
      darwinModules.default = import ./nix/module.nix;
      darwinModules.notes-intake = import ./nix/notes-intake.nix self;
      checks = forAllSystems (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          evaluate = settings: (nixpkgs.lib.evalModules {
            specialArgs = { inherit pkgs; };
            modules = [
              self.darwinModules.default
              self.darwinModules.notes-intake
              ({ lib, ... }: {
                options = {
                  environment.systemPackages = lib.mkOption {
                    type = lib.types.listOf lib.types.package;
                    default = [ ];
                  };
                  system.activationScripts.postActivation.text = lib.mkOption {
                    type = lib.types.lines; default = "";
                  };
                  launchd.user.agents = lib.mkOption {
                    type = lib.types.attrs; default = { };
                  };
                  assertions = lib.mkOption { type = lib.types.listOf lib.types.attrs; default = [ ]; };
                  homebrew = lib.mkOption { type = lib.types.attrs; default = {
                    enable = true; user = "test-user"; prefix = "/test-brew"; casks = [ ];
                  }; };
                  system.activationScripts.homebrew.text = lib.mkOption {
                    type = lib.types.lines; default = "";
                  };
                };
              })
              settings
            ];
          }).config;
          package = self.packages.${system}.receptor;
        in {
          inherit package;
          notes-cli = pkgs.runCommand "receptor-notes-cli-check" {} ''
            ${self.packages.${system}.notes-intake}/bin/notes-intake --help
            touch $out
          '';
          notes-module = let
            enabled = evaluate {
              services.receptor-notes-intake = { enable = true; user = "local-user"; };
            };
            heartbeatCommand = [ "/path/to/supplier" "notes-heartbeat" ];
            monitored = evaluate {
              services.receptor-notes-intake = {
                enable = true;
                user = "local-user";
                healthcheckUrlCommand = heartbeatCommand;
              };
            };
          in
            assert (evaluate { }).launchd.user.agents == { };
            assert enabled.launchd.user.agents.receptor-notes-intake.serviceConfig.StartInterval == 300;
            assert enabled.launchd.user.agents.receptor-notes-intake.serviceConfig.Label == "org.receptor.notes-intake";
            assert enabled.launchd.user.agents.receptor-notes-intake.serviceConfig.EnvironmentVariables.NOTES_INTAKE_STATE_DIR == "/Users/local-user/.local/state/synapse-notes-intake";
            assert !(enabled.launchd.user.agents.receptor-notes-intake.serviceConfig.EnvironmentVariables ? NOTES_INTAKE_HEALTHCHECK_URL_COMMAND);
            assert monitored.launchd.user.agents.receptor-notes-intake.serviceConfig.EnvironmentVariables.NOTES_INTAKE_HEALTHCHECK_URL_COMMAND == builtins.toJSON heartbeatCommand;
            pkgs.runCommand "receptor-notes-module-check" { } "touch $out";
          module = assert (evaluate { }).environment.systemPackages == [ ];
            assert (evaluate { programs.receptor.enable = true; }).system.activationScripts.homebrew.text == "";
            assert (evaluate { programs.receptor.enable = true; }).environment.systemPackages == [ package ];
            assert (evaluate {
              programs.receptor = { enable = true; package = pkgs.hello; };
            }).environment.systemPackages == [ pkgs.hello ];
            pkgs.runCommand "receptor-module-check" { } "touch $out";
        });
    };
}
