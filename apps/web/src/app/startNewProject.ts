import { browserLocalStorage } from "../storage/browserStorage";

export async function resetNewProjectStorage() {
  const { clearNewProjectStorage } = await import("../projects/newProject");
  clearNewProjectStorage(browserLocalStorage());
}
