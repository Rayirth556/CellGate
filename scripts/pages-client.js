"use strict";

window.cellGatePages = (() => {
  let worker;
  let nextId = 0;
  const pending = new Map();

  function request(route, args) {
    if (!worker) {
      worker = new Worker(new URL("pages-worker.js", document.baseURI));
      worker.onmessage = ({data: {id, data, error}}) => {
        const reply = pending.get(id);
        if (!reply) return;
        pending.delete(id);
        if (error !== undefined) reply.reject(new Error(error));
        else reply.resolve(data);
      };
      worker.onerror = () => {
        for (const reply of pending.values()) {
          reply.reject(new Error("The browser could not start the CellGate worker."));
        }
        pending.clear();
        worker.terminate();
        worker = null;
      };
    }
    const id = ++nextId;
    return new Promise((resolve, reject) => {
      pending.set(id, {resolve, reject});
      worker.postMessage({id, route, args});
    });
  }

  function parse(path) {
    const url = new URL(path, document.baseURI);
    return {route: url.pathname.split("/").pop(), args: Object.fromEntries(url.searchParams)};
  }

  async function requestResponse(path, options) {
    const {route, args} = parse(path);
    try {
      const result = await request(route, options?.body ? JSON.parse(options.body) : args);
      return {ok: true, json: async () => result};
    } catch (error) {
      return {ok: false, json: async () => ({error: error.message})};
    }
  }

  function stream(path) {
    const {route, args} = parse(path);
    let closed = false;
    let timer;
    const source = {close() { closed = true; clearTimeout(timer); }};
    request(route, args).then((packets) => {
      let index = 0;
      function emit() {
        if (closed || index >= packets.length) return;
        source.onmessage?.({data: JSON.stringify(packets[index++])});
        if (!closed) timer = setTimeout(emit, Number(args.delay) * 1000);
      }
      emit();
    }).catch(() => {
      if (!closed) source.onerror?.();
    });
    return source;
  }

  async function download(path, filename) {
    const {route, args} = parse(path);
    const csv = await request(route, args);
    const url = URL.createObjectURL(new Blob([csv], {type: "text/csv;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return {requestResponse, stream, download};
})();
