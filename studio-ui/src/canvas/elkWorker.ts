import { computeLayout } from "./computeLayout";
self.onmessage = async ({ data }) => {
  try {
    self.postMessage(await computeLayout(data));
  } catch (error) {
    self.postMessage({ error: String(error) });
  }
};
