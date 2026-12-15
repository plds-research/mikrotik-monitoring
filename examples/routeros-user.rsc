# Read-only monitoring account on the router (RouterOS 7).
# Policies ssh + read only, key login only, one source address.
/user group add name=monitor \
    policy=ssh,read,!local,!telnet,!ftp,!reboot,!write,!policy,!test,!winbox,!password,!web,!sniff,!sensitive,!api,!romon,!rest-api
# RouterOS insists on a password: set a long random one and do not keep it.
/user add name=monitoring group=monitor address=198.51.100.10/32 password="<40 random characters>"
# Public half of the key the exporter host generated:
#   ssh-keygen -t ed25519 -N '' -C routeros-ssh-exporter -f /etc/routeros-ssh-exporter/ssh/id_ed25519
/user ssh-keys add user=monitoring key="ssh-ed25519 AAAA... routeros-ssh-exporter"
# Key-only logins for accounts that have a key:
/ip ssh set password-authentication=yes-if-no-key
# The source address must reach /ip service ssh (its `address` list and the firewall).
