package org.zalava.modules.voicelinux;

import java.util.List;
import org.zalava.api.ModuleDescriptor;
import org.zalava.api.ProviderFactory;
import org.zalava.api.ZalavaModule;
import org.zalava.api.extensions.web.ZalavaWebExtension;

public final class LinuxVoiceModule implements ZalavaModule {
  @Override
  public ModuleDescriptor descriptor() {
    return new ModuleDescriptor(
        "zalava-module-voice-client-linux",
        LinuxVoiceModule.class.getPackage().getImplementationVersion(),
        "Linux Voice Client",
        "Set up restricted room voice on Linux");
  }

  @Override
  public List<ProviderFactory> providerFactories() {
    return List.of();
  }

  @Override
  public List<ZalavaWebExtension> webExtensions() {
    return List.of(new LinuxVoiceSetup());
  }
}
