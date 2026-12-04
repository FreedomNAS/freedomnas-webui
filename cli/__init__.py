"""
fnas-cli: FreedomNAS from a terminal.

Administrators log in to it over SSH and on the console. Every command is a
request to the WebUI's API through its local socket, so the CLI does what
the WebUI's buttons do, with the same checks; the kernel says who is asking,
no password is typed again. `!shell` opens the edition's own shell, and any
command run without a terminal (scp, sftp, rsync, zfs send over SSH) goes
straight to that shell.
"""
