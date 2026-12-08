"use strict";

(() => {
  const editor = document.getElementById("resultOpenEditor");
  const vault = document.getElementById("resultSaveVault");
  if (!editor || !vault) return;
  const remote = /^\/apps\/(imagine|imagine_pony)\/$/.test(location.pathname);
  let bridge = null;
  let selected = null;

  function update() {
    editor.hidden = !selected || !(bridge || remote);
    vault.hidden = !selected || !bridge;
  }

  window.setStudioResult = (source, plate) => {
    selected = plate?.dataset.promptId && plate.dataset.outputIndex !== undefined ? {
      source,
      prompt_id: plate.dataset.promptId,
      output_index: Number(plate.dataset.outputIndex),
    } : null;
    update();
  };

  function onTransfer(destination) {
    if (!selected) return;
    if (bridge) {
      bridge.transfer(selected.prompt_id, selected.output_index, destination);
    } else if (remote && destination === "ieditor") {
      location.assign("../ieditor/?" + new URLSearchParams(selected));
    }
  }

  editor.addEventListener("click", () => onTransfer("ieditor"));
  vault.addEventListener("click", () => onTransfer("promptvault"));
  if (window.qt?.webChannelTransport) {
    const script = document.createElement("script");
    script.src = "qrc:///qtwebchannel/qwebchannel.js";
    script.addEventListener("load", () => {
      new QWebChannel(qt.webChannelTransport, (channel) => {
        bridge = channel.objects.studioResults;
        update();
      });
    });
    document.head.append(script);
  }
})();
