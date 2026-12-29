# fish completions for lubox

function __fish_lubox_needs_command
    test (count (commandline -opc)) -eq 1
end

function __fish_lubox_using_command
    set -l tokens (commandline -opc)
    contains -- "$tokens[2]" $argv
end

function __fish_lubox_proxy_arg
    set -l tokens (commandline -opc)
    test "$tokens[2]" = socket-proxy; or return 1
    # Count positional arguments, skipping --engine VALUE and --engine=VALUE.
    set -l args (string match -v -- '--engine=*' $tokens[3..-1])
    set -l i (contains -i -- --engine $args)
    if test -n "$i"
        set -e args[$i]
        set -e args[$i]
    end
    test (count $args) -eq "$argv[1]"
end

function __fish_lubox_boxes
    command lubox __fish-complete boxes 2>/dev/null
end

function __fish_lubox_commands
    command lubox __fish-complete commands 2>/dev/null
end

function __fish_lubox_engines
    command lubox __fish-complete engines 2>/dev/null
end

complete -c lubox -f

complete -c lubox -f -n '__fish_lubox_needs_command' -a '(__fish_lubox_commands)'
complete -c lubox -f -s h -l help -d 'Show help'

complete -c lubox -f -n 'not __fish_lubox_needs_command; and not __fish_lubox_using_command host-exec' -l engine -r -a '(__fish_lubox_engines)' -d 'Container engine'

complete -c lubox -f -n '__fish_lubox_using_command create' -l image -r -d 'Base image'
complete -c lubox -f -n '__fish_lubox_using_command create' -l no-host-exec -d 'Disable host-exec bridge'
complete -c lubox -f -n '__fish_lubox_using_command create' -l rebuild -d 'Recreate existing container'
complete -c lubox -f -n '__fish_lubox_using_command create' -l bwrap -d 'Allow unprivileged bubblewrap'
complete -c lubox -f -n '__fish_lubox_using_command create' -l cgroup-limits -d 'Delegate per-action resource limits (Podman and bwrap)'
complete -c lubox -f -n '__fish_lubox_using_command reconfigure' -l bwrap -d 'Enable bubblewrap in a stopped container, retaining a backup'
complete -c lubox -f -n '__fish_lubox_using_command reconfigure' -l cgroup-limits -d 'Enable per-action resource delegation in a stopped Podman container'

complete -c lubox -f -n '__fish_lubox_using_command enter' -l xquartz -d 'Enable XQuartz forwarding'

complete -c lubox -f -n '__fish_lubox_using_command destroy' -s f -l force -d 'Force removal and remove image'

complete -c lubox -f -n '__fish_lubox_using_command enter' -l fast -d 'Use cached Linux runtime state'
complete -c lubox -f -n '__fish_lubox_using_command enter-default' -l try -d 'Do nothing when there is no Lubox container'
complete -c lubox -f -n '__fish_lubox_using_command reconfigure destroy start stop enter exec code-server' -a '(__fish_lubox_boxes)' -d 'Container'
complete -c lubox -f -n '__fish_lubox_proxy_arg 0' -a restart -d 'Restart socket proxies'
complete -c lubox -f -n '__fish_lubox_proxy_arg 1' -a '(__fish_lubox_boxes)' -d 'Container'
complete -c lubox -f -n '__fish_lubox_proxy_arg 2' -a 'all gpg' -d 'Proxy type'

complete -c lubox -f -n '__fish_lubox_using_command code-server' -l port -r -d 'Local browser port'
complete -c lubox -f -n '__fish_lubox_using_command code-server' -l container-port -r -d 'Container code-server port'
complete -c lubox -f -n '__fish_lubox_using_command code-server' -l host -d 'Listen on all host interfaces'
complete -c lubox -f -n '__fish_lubox_using_command code-server' -l auth -r -a 'none password' -d 'Authentication mode'
complete -c lubox -f -n '__fish_lubox_using_command code-server' -l password -r -d 'Password for auth'
complete -c lubox -f -n '__fish_lubox_using_command code-server' -l no-open -d 'Do not open browser'
complete -c lubox -f -n '__fish_lubox_using_command code-server' -l install-only -d 'Only install code-server'
complete -c lubox -f -n '__fish_lubox_using_command code-server' -l reinstall -d 'Reinstall latest code-server'

complete -c lubox -f -n '__fish_lubox_using_command enable' -a 'xquartz' -d 'Enable XQuartz forwarding'

complete -c lubox -f -n '__fish_lubox_using_command enter exec' -a '--' -d 'Run command'
complete -c lubox -f -n '__fish_lubox_using_command enable' -l shell -r -a 'sh fish json' -d 'Output format'
