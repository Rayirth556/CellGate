// Run the same Python model in a worker so loading and computation do not block the UI.
const runtimeURL = "https://cdn.jsdelivr.net/pyodide/v0.29.3/full/";
let startup;

async function initialize() {
  importScripts(runtimeURL + "pyodide.js");
  const runtime = await loadPyodide({indexURL: runtimeURL});
  const archive = fetch("cellgate-runtime.zip").then(async (response) => {
    if (!response.ok) throw new Error("Could not load the CellGate model and sample data.");
    return response.arrayBuffer();
  });
  const [data] = await Promise.all([archive, runtime.loadPackage("scikit-learn")]);
  runtime.unpackArchive(data, "zip", {extractDir: "."});
  return runtime.runPython("from scripts.pages_api import dispatch_json\ndispatch_json");
}

self.onmessage = async ({data: {id, route, args}}) => {
  try {
    startup ??= initialize();
    const dispatch = await startup;
    self.postMessage({id, ...JSON.parse(dispatch(route, JSON.stringify(args)))});
  } catch (error) {
    self.postMessage({id, error: error.message || "The CellGate model could not start."});
  }
};
