package org.zalava.modules.voicelinux;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.assertj.core.api.Assertions.tuple;

import java.io.IOException;
import java.io.InputStream;
import java.nio.file.Path;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.zalava.api.testing.ModuleContractKit;
import org.zalava.api.testing.WebExtensionFixture;

class LinuxVoiceModuleTest {
  @Test
  void builtJarExposesSetupAndScriptThroughWebContract() throws Exception {
    try (var kit =
        ModuleContractKit.load(
            Path.of(System.getProperty("module.artifact")),
            List.of(),
            "zalava-module-voice-client-linux",
            System.getProperty("module.version"))) {
      assertThat(kit.module().providerFactories()).isEmpty();
      assertThat(kit.module().webExtensions()).hasSize(1);
      var web = kit.webExtensions();
      assertThat(web.pages())
          .extracting(WebExtensionFixture.RegisteredPage::pageId)
          .containsExactly("voice-setup");
      assertThat(web.routesFor("voice-setup"))
          .extracting(
              WebExtensionFixture.RegisteredRoute::method,
              WebExtensionFixture.RegisteredRoute::path)
          .containsExactly(tuple("GET", "/"), tuple("GET", "/setup.js"));
      assertThat(web.invoke("GET", "/").body())
          .contains("Linux voice setup", "voice-pair", "setup.js");
      var script = web.invoke("GET", "/setup.js");
      assertThat(script.contentType()).isEqualTo("text/javascript");
      assertThat(script.body()).contains("/api/voice/rooms/issue", "X-XSRF-TOKEN");
      var setup = kit.module().webExtensions().getFirst();
      var resource = setup.getClass().getDeclaredMethod("resource", String.class, String.class);
      resource.setAccessible(true);
      assertThatThrownBy(() -> resource.invoke(null, "/missing", "text/html"))
          .hasCauseInstanceOf(IllegalStateException.class);
      var read =
          setup.getClass().getDeclaredMethod("readResource", InputStream.class, String.class);
      read.setAccessible(true);
      var broken =
          new InputStream() {
            @Override
            public int read() throws IOException {
              throw new IOException("unreadable");
            }
          };
      assertThatThrownBy(() -> read.invoke(null, broken, "text/html"))
          .hasCauseInstanceOf(IllegalStateException.class);
    }
  }
}
