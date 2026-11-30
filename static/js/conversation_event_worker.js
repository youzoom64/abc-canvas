const conversationPorts = new Set();
let conversationSource = null;

function broadcastConversationEvent(message) {
  for (const port of [...conversationPorts]) {
    try {
      port.postMessage(message);
    } catch (_error) {
      conversationPorts.delete(port);
    }
  }
}

function ensureConversationSource() {
  if (conversationSource && conversationSource.readyState !== EventSource.CLOSED) {
    return;
  }
  conversationSource = new EventSource("/api/conversation-events/all");
  conversationSource.addEventListener("conversation-message", (event) => {
    try {
      broadcastConversationEvent({
        type: "conversation-message",
        payload: JSON.parse(event.data || "{}"),
      });
    } catch (_error) {
      broadcastConversationEvent({ type: "stream-error" });
    }
  });
  conversationSource.onerror = () => {
    broadcastConversationEvent({ type: "stream-error" });
  };
}

function releaseConversationPort(port) {
  conversationPorts.delete(port);
  try {
    port.close();
  } catch (_error) {
    // The document may already have closed its side of the port.
  }
  if (!conversationPorts.size && conversationSource) {
    conversationSource.close();
    conversationSource = null;
  }
}

self.onconnect = (event) => {
  const port = event.ports[0];
  conversationPorts.add(port);
  port.onmessage = (messageEvent) => {
    if (messageEvent.data?.type === "disconnect") {
      releaseConversationPort(port);
    }
  };
  port.start();
  ensureConversationSource();
  port.postMessage({ type: "ready" });
};
