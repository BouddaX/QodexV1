# Setting up SSH key access to a remote machine

Qodex's remote tools (`mac_list`, `mac_read`, `mac_run`, `mac_copy`) need
password-less SSH access to the target machine. Here's the short version.

## 1. Generate a key pair (on the machine running Qodex)

```powershell
ssh-keygen -t ed25519 -f C:\Users\you\.ssh\id_ed25519_qodex -C "qodex-agent"
```

Leave the passphrase empty if you want fully unattended access, or set one
and use an SSH agent.

## 2. Enable SSH on the remote machine

On a Mac: System Settings → General → Sharing → turn on **Remote Login**,
and allow your user.

## 3. Add the public key to the remote machine

On the remote machine (e.g. over its own Terminal, or via a first
password-based SSH login):

```bash
mkdir -p ~/.ssh && chmod 700 ~/.ssh
printf '%s\n' 'ssh-ed25519 AAAA... qodex-agent' >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
chmod go-w ~
```

Replace the key string with the contents of your `.pub` file
(`id_ed25519_qodex.pub`).

## 4. Find the remote machine's IP

On the Mac:

```bash
ipconfig getifaddr en0
```

(Try `en1` if that's empty.) Both machines need to be on the same network.
Consider reserving this IP for the machine in your router settings, since a
changed IP will break `mac_user_host` in `config.json`.

## 5. Test it

```powershell
ssh -i C:\Users\you\.ssh\id_ed25519_qodex you@REMOTE_IP "echo key works"
```

If it prints `key works` with no password prompt, you're done. Put the key
path and `user@ip` into `config.json`.

## Troubleshooting

- **Connection refused / timed out** — Remote Login is off, or a firewall is
  blocking it, or the machines aren't on the same network.
- **Permission denied (publickey)** — re-check the `chmod` commands above,
  and make sure the key line in `authorized_keys` is on a single line.
- **Asks for a password anyway** — you probably forgot `-i <key path>`, so
  SSH used your default key instead of the one you generated.
