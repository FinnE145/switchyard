// The only script the pages carry: fetch options from the server, call the
// browser's WebAuthn API, post the result back. It decides nothing.
(function () {
  function b64uToBytes(text) {
    var pad = "=".repeat((4 - (text.length % 4)) % 4);
    var raw = atob((text + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, function (c) { return c.charCodeAt(0); });
  }
  function bytesToB64u(buffer) {
    var raw = String.fromCharCode.apply(null, new Uint8Array(buffer));
    return btoa(raw).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }
  function post(url, body) {
    return fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {})
    }).then(function (response) {
      return response.json().then(function (data) {
        if (!response.ok) { throw new Error(data.error || "Failed."); }
        return data;
      });
    });
  }
  function creation(options) {
    options.challenge = b64uToBytes(options.challenge);
    options.user.id = b64uToBytes(options.user.id);
    (options.excludeCredentials || []).forEach(function (c) { c.id = b64uToBytes(c.id); });
    return options;
  }
  function request(options) {
    options.challenge = b64uToBytes(options.challenge);
    (options.allowCredentials || []).forEach(function (c) { c.id = b64uToBytes(c.id); });
    return options;
  }
  function register(name) {
    return post("/account/passkeys/options").then(function (options) {
      return navigator.credentials.create({ publicKey: creation(options) });
    }).then(function (cred) {
      return post("/account/passkeys/verify", {
        name: name,
        credential: {
          id: cred.id, rawId: bytesToB64u(cred.rawId), type: cred.type,
          response: {
            clientDataJSON: bytesToB64u(cred.response.clientDataJSON),
            attestationObject: bytesToB64u(cred.response.attestationObject),
            transports: cred.response.getTransports ? cred.response.getTransports() : []
          }
        }
      });
    });
  }
  function assert(prefix, next) {
    return post(prefix + "/options").then(function (options) {
      return navigator.credentials.get({ publicKey: request(options) });
    }).then(function (cred) {
      return post(prefix + "/verify", {
        next: next,
        credential: {
          id: cred.id, rawId: bytesToB64u(cred.rawId), type: cred.type,
          response: {
            clientDataJSON: bytesToB64u(cred.response.clientDataJSON),
            authenticatorData: bytesToB64u(cred.response.authenticatorData),
            signature: bytesToB64u(cred.response.signature),
            userHandle: cred.response.userHandle ? bytesToB64u(cred.response.userHandle) : null
          }
        }
      });
    });
  }
  document.querySelectorAll("[data-passkey]").forEach(function (button) {
    button.addEventListener("click", function () {
      var kind = button.getAttribute("data-passkey");
      var next = button.getAttribute("data-next") || "";
      var out = document.querySelector("[data-passkey-error]");
      if (out) { out.hidden = true; }
      var run;
      if (kind === "register") {
        run = register(document.getElementById("passkey-name").value);
      } else {
        run = assert(kind === "login" ? "/login/passkey" : "/account/fresh/passkey", next);
      }
      run.then(function (data) {
        window.location = data.next;
      }).catch(function (err) {
        if (out) { out.textContent = "Error: " + (err.message || "Passkey failed."); out.hidden = false; }
      });
    });
  });
})();
