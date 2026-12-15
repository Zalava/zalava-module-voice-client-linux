package org.zalava.modules.voicelinux;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import org.zalava.api.extensions.web.WebExtensionDescriptor;
import org.zalava.api.extensions.web.WebExtensionRegistry;
import org.zalava.api.extensions.web.ZalavaWebExtension;
import org.zalava.api.extensions.web.ZalavaWebResponse;

final class LinuxVoiceSetup implements ZalavaWebExtension {
  @Override
  public WebExtensionDescriptor descriptor() {
    return new WebExtensionDescriptor(
        "zalava-module-voice-client-linux",
        "voice-setup",
        "Linux Voice",
        "Pair a Linux voice client with a restricted room.");
  }

  @Override
  public void register(WebExtensionRegistry registry) {
    registry
        .page("voice-setup")
        .title("Linux Voice")
        .description("Set up a room voice client")
        .navSection("apps")
        .get("/", request -> resource("/voice-setup.html", "text/html"))
        .get("/setup.js", request -> resource("/voice-setup.js", "text/javascript"));
  }

  private static ZalavaWebResponse resource(String path, String contentType) {
    return readResource(LinuxVoiceSetup.class.getResourceAsStream(path), contentType);
  }

  private static ZalavaWebResponse readResource(InputStream resource, String contentType) {
    try (var stream = resource) {
      if (stream == null) throw new IllegalStateException("Missing setup resource");
      return new ZalavaWebResponse(
          200, contentType, new String(stream.readAllBytes(), StandardCharsets.UTF_8));
    } catch (IOException failure) {
      throw new IllegalStateException("Unable to load setup resource", failure);
    }
  }
}
