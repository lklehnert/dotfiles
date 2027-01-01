# Reuse the installed Codex CLI's completions without starting a container.
if command -q codex
    command codex completion fish 2>/dev/null |
        string replace -a '__fish_codex_' '__fish_sandboxed_codex_' |
        string replace -r '^complete -c codex ' 'complete -c sandboxed-codex ' |
        source
    if functions -q __fish_sandboxed_codex_global_optspecs
        set -l codex_options (__fish_sandboxed_codex_global_optspecs)
        function __fish_sandboxed_codex_global_optspecs --inherit-variable codex_options
            printf '%s\n' $codex_options share-ssh-agent
        end
    end
else
    complete -c sandboxed-codex --wraps codex
end

complete -c sandboxed-codex -n 'test (count (commandline -opc)) -eq 1' \
    -l share-ssh-agent -d 'Share the current SSH agent with the container'
