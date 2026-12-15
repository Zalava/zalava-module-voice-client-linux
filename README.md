# Zalava Linux voice client

This repository contains a Zalava setup module and a manually installed Linux
voice client. The module lets an administrator inspect room revisions, choose
configured commands, issue or revoke a room credential and prepare settings for
the client. The client can run on the Zalava computer or another Linux host.

The host must provide the room voice API from Zalava PR #171 or a release that
includes it. The module does not install software on the Linux computer.

Build the module JAR and client archive using Java 25.

```sh
./gradlew check linuxClientArchive
```

The JAR is in `build/libs/` and the manually installable archive is in
`build/distributions/`. Extract the archive on the Linux computer and follow
its [client instructions](client/README.md), including model files, audio
dependencies, trusted HTTPS, service setup and physical microphone and speaker
checks. Install the module JAR in Zalava and open Apps → Linux Voice to create
the room credential and endpoint settings. Treat the credential as a password.

The wake-word and voice-activity models execute locally. The client sends a
bounded utterance to the configured host over HTTPS. The host enforces room
permissions and the selected speech providers handle transcription and speech.
The room does not access personal chats or general conversation.
