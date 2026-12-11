self.addEventListener("install", event => {
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", event => {
  let data = {
    title: "FuteVision",
    body: "Existe uma atualização ao vivo.",
    url: "/",
  };
  try {
    if (event.data) data = {...data, ...event.data.json()};
  } catch {
    // The notification still works with the factual default message.
  }
  event.waitUntil(
    self.registration.showNotification(data.title, {
      body: data.body,
      icon: "logo.svg",
      badge: "logo.svg",
      tag: data.url,
      data: {url: data.url},
    })
  );
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const destination = new URL(event.notification.data?.url || "/", self.location.origin).href;
  event.waitUntil(
    self.clients.matchAll({type: "window", includeUncontrolled: true}).then(clients => {
      const existing = clients.find(client => client.url === destination);
      if (existing) {
        existing.focus();
        return;
      }
      self.clients.openWindow(destination);
    })
  );
});
