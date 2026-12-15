(() => {
  const status = document.getElementById("voice-status");
  const rooms = document.getElementById("voice-rooms");
  const commands = document.getElementById("voice-commands");
  const form = document.getElementById("voice-pair");
  const token = document.getElementById("voice-token");
  const result = document.getElementById("voice-result");
  const origin = document.getElementById("voice-origin");
  origin.value = window.location.origin;
  const locationChoice = document.getElementById("voice-location");
  const locationHelp = document.getElementById("voice-location-help");
  const updateLocation = () => {
    locationHelp.textContent = locationChoice.value === "same"
      ? "The current server address is suggested. Confirm it resolves on the Zalava computer."
      : "Enter an HTTPS address that the other Linux computer can reach.";
  };
  locationChoice.addEventListener("change", updateLocation);
  updateLocation();
  const csrf = () => {
    const cookie = document.cookie.split("; ").find(value => value.startsWith("XSRF-TOKEN="));
    return cookie ? decodeURIComponent(cookie.slice("XSRF-TOKEN=".length)) : "";
  };
  const get = async path => {
    const response = await fetch(path, {credentials: "same-origin", cache: "no-store"});
    if (!response.ok) throw new Error("Unable to load room setup. Sign in as an administrator over HTTPS.");
    return response.json();
  };
  async function refresh() {
    const [existing, options] = await Promise.all([get("/api/voice/rooms"), get("/api/voice/rooms/options")]);
    rooms.replaceChildren();
    for (const room of existing) {
      const line = document.createElement("div");
      line.className = "mb-3";
      const description = document.createElement("span");
      description.textContent = room.room + " · revision " + room.revision + " · " + room.status + " · " + room.commands.join(", ");
      const choose = document.createElement("button");
      choose.type = "button";
      choose.className = "button is-small is-light ml-2";
      choose.textContent = "Select";
      choose.addEventListener("click", () => {
        document.getElementById("voice-room").value = room.room;
        document.getElementById("voice-revision").value = room.revision;
        for (const box of commands.querySelectorAll("input")) box.checked = room.commands.includes(box.value);
      });
      line.append(description, choose);
      if (room.status === "ACTIVE") {
        const revoke = document.createElement("button");
        revoke.type = "button";
        revoke.className = "button is-small is-danger is-light ml-2";
        revoke.textContent = "Revoke";
        revoke.addEventListener("click", async () => {
          if (!window.confirm("Revoke the credential for " + room.room + "?")) return;
          try {
            const response = await fetch("/api/voice/rooms/revoke", {
              method: "POST", credentials: "same-origin", cache: "no-store",
              headers: {"Content-Type": "application/json", "X-XSRF-TOKEN": csrf()},
              body: JSON.stringify({room: room.room, revision: room.revision})
            });
            if (!response.ok) throw new Error("Unable to revoke. Refresh and check the room revision.");
            await refresh();
          } catch (error) { status.textContent = error.message; }
        });
        line.append(revoke);
      }
      rooms.append(line);
    }
    commands.replaceChildren();
    for (const option of options) {
      const label = document.createElement("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = option.name;
      label.append(box, document.createTextNode(" " + option.name + " — “" + option.phrase + "” · " + option.provider + "/" + option.operation + " · " + JSON.stringify(option.fixed)));
      commands.append(label, document.createElement("br"));
    }
    status.textContent = options.length ? "Select the actions this room may use." : "No room commands are configured. The room can greet and refuse requests.";
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    result.hidden = true;
    token.value = "";
    let url;
    try {
      url = new URL(origin.value);
      if (url.protocol !== "https:" || url.username || url.password || url.pathname !== "/" || url.search || url.hash)
        throw new Error();
    } catch {
      status.textContent = "Enter a bare HTTPS server address.";
      return;
    }
    const body = {
      room: document.getElementById("voice-room").value,
      revision: Number(document.getElementById("voice-revision").value),
      commands: Array.from(commands.querySelectorAll("input:checked"), box => box.value)
    };
    try {
      const response = await fetch("/api/voice/rooms/issue", {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: {"Content-Type": "application/json", "X-XSRF-TOKEN": csrf()},
        body: JSON.stringify(body)
      });
      if (!response.ok) throw new Error(response.status === 409
        ? "The revision changed. Refresh the room list and try again."
        : "Unable to issue credential. Check the room name, permissions and HTTPS connection.");
      const issued = await response.json();
      token.value = issued.token;
      document.getElementById("voice-endpoint").textContent = "ORIGIN=" + url.origin + "\nROOM=" + issued.room;
      result.hidden = false;
      document.getElementById("voice-revision").value = issued.revision;
      await refresh();
    } catch (error) {
      status.textContent = error.message;
    }
  });
  refresh().catch(error => { status.textContent = error.message; form.hidden = true; });
})();
