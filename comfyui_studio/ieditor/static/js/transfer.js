/* Ask where to put a verified result from another Studio tool. */
(() => {
  "use strict";
  const promptIdPattern = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
  const sources = new Set(["imagine", "imagine_pony"]);

  function normalizeRequest(request) {
    const {source, prompt_id, output_index} = request || {};
    if (!sources.has(source) || typeof prompt_id !== "string" || !promptIdPattern.test(prompt_id)
      || !Number.isSafeInteger(output_index) || output_index < 0) return null;
    return {source, prompt_id: prompt_id.toLowerCase(), output_index};
  }

  window.createStudioResultReceiver = ({ready, hasSource, accept, onError}) => {
    const dialog = document.getElementById("studioResultDialog");
    const addReference = document.getElementById("studioResultReference");
    let active = null, lastApplied = null;

    function chooseSlot() {
      addReference.disabled = !hasSource();
      dialog.returnValue = "cancel";
      return new Promise((resolve) => {
        dialog.addEventListener("close", () => {
          const value = dialog.returnValue;
          resolve(value === "source" ? 0 : value === "reference" ? 1 : null);
        }, {once: true});
        dialog.showModal();
      });
    }

    async function receive(request, key) {
      try {
        await ready();
        const index = await chooseSlot();
        if (index === null) return false;
        await accept(request, index);
        lastApplied = {key, until: Date.now() + 1500};
        return true;
      } catch (error) {
        onError(error);
        return false;
      } finally { active = null; }
    }

    function receiveStudioResult(value) {
      const request = normalizeRequest(value);
      if (!request) return Promise.resolve(false);
      const key = JSON.stringify(request);
      if (active) return active.key === key ? active.promise : Promise.resolve(false);
      if (lastApplied?.key === key && Date.now() < lastApplied.until) return Promise.resolve(true);
      const promise = receive(request, key);
      active = {key, promise};
      return promise;
    }

    function receiveLocation() {
      const url = new URL(window.location.href);
      const index = url.searchParams.get("output_index");
      const request = normalizeRequest({
        source: url.searchParams.get("source"),
        prompt_id: url.searchParams.get("prompt_id"),
        output_index: /^\d+$/.test(index || "") ? Number(index) : NaN,
      });
      if (!request) return false;
      for (const key of Object.keys(request)) url.searchParams.delete(key);
      window.history.replaceState(window.history.state, "", url);
      void receiveStudioResult(request);
      return true;
    }

    return {receiveStudioResult, receiveLocation};
  };
})();
