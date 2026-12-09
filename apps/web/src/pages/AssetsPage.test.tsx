import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AssetsPage } from "./AssetsPage.tsx";

const canonicalApi = vi.hoisted(() => ({
  listAgentCanvasMyAssets: vi.fn(),
  listAgentCanvasRecommendedAssets: vi.fn(),
  sendAssetSpecialistChat: vi.fn(),
  scrapeProductSku: vi.fn(),
  uploadProductAsset: vi.fn(),
  createProductAssetFromSku: vi.fn(),
}));

vi.mock("../api/agentCanvasApi.ts", () => ({
  agentCanvasApi: canonicalApi,
  isV2ApiError: () => false,
}));

function imageLibraryItem(scope: "my" | "recommended", category: string) {
  return {
    entity_id: `${scope}-${category}-entity`,
    scope,
    entity_type:
      category === "characters"
        ? "character"
        : category === "scenes"
          ? "scene"
          : category === "products"
            ? "product"
            : "prop",
    library_category: category,
    display_name: `${scope} ${category}`,
    tags: [category],
    status: "active",
    preview_url: `/api/v2/assets/${scope}-${category}-thumbnail/content`,
    preview_member: {
      asset_id: `${scope}-${category}-asset`,
      version_id: `${scope}-${category}-version`,
      public_url: `/api/v2/assets/${scope}-${category}-asset/content`,
    },
  };
}

function imageLibraryItems(scope: "my" | "recommended", category: string, count: number) {
  return Array.from({ length: count }, (_, index) => ({
    ...imageLibraryItem(scope, category),
    entity_id: `${scope}-${category}-entity-${index + 1}`,
    display_name: `${scope} ${category} ${index + 1}`,
    preview_member: {
      asset_id: `${scope}-${category}-asset-${index + 1}`,
      version_id: `${scope}-${category}-version-${index + 1}`,
      public_url: `/api/v2/assets/${scope}-${category}-asset-${index + 1}/content`,
    },
  }));
}

describe("AssetsPage", () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    canonicalApi.listAgentCanvasMyAssets.mockReset();
    canonicalApi.listAgentCanvasRecommendedAssets.mockReset();
    canonicalApi.sendAssetSpecialistChat.mockReset();
    canonicalApi.sendAssetSpecialistChat.mockResolvedValue({
      role: "character",
      skill_id: "video_agent_character_design",
      model_ref: "fake:specialist-chat",
      reply: "Here is a tailored character design direction.",
    });
    canonicalApi.listAgentCanvasMyAssets.mockResolvedValue({
      items: [imageLibraryItem("my", "characters")],
    });
    canonicalApi.listAgentCanvasRecommendedAssets.mockResolvedValue({
      items: [imageLibraryItem("recommended", "characters")],
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("loads My Assets by category through the canonical Agent Canvas API", async () => {
    render(<AssetsPage />);

    await waitFor(() => {
      expect(canonicalApi.listAgentCanvasMyAssets).toHaveBeenCalledWith("characters");
    });
    expect(canonicalApi.listAgentCanvasRecommendedAssets).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("tab", { name: "Scenes" }));
    await waitFor(() => {
      expect(canonicalApi.listAgentCanvasMyAssets).toHaveBeenLastCalledWith("scenes");
    });

    fireEvent.click(screen.getByRole("tab", { name: "Products" }));
    await waitFor(() => {
      expect(canonicalApi.listAgentCanvasMyAssets).toHaveBeenLastCalledWith("products");
    });

    fireEvent.click(screen.getByRole("tab", { name: "Props" }));
    await waitFor(() => {
      expect(canonicalApi.listAgentCanvasMyAssets).toHaveBeenLastCalledWith("props");
    });
  });

  it("navigates across separated Products and Props tabs via preserved related entities", async () => {
    const productItem = {
      ...imageLibraryItem("my", "products"),
      entity_id: "ent-product-1",
      display_name: "Hero Bottle",
      related_entities: [
        {
          entity_id: "ent-prop-1",
          display_name: "Glass Tray",
          entity_type: "prop",
          library_category: "props",
          relation_kind: "shared_workflow",
          preview_url: "/api/v2/assets/prop-thumb/content",
        },
      ],
    };
    const propItem = {
      ...imageLibraryItem("my", "props"),
      entity_id: "ent-prop-1",
      display_name: "Glass Tray",
      related_entities: [
        {
          entity_id: "ent-product-1",
          display_name: "Hero Bottle",
          entity_type: "product",
          library_category: "products",
          relation_kind: "shared_workflow",
          preview_url: "/api/v2/assets/product-thumb/content",
        },
      ],
    };
    canonicalApi.listAgentCanvasMyAssets.mockImplementation(async (category: string) => {
      if (category === "products") return { items: [productItem] };
      if (category === "props") return { items: [propItem] };
      return { items: [imageLibraryItem("my", category)] };
    });

    render(<AssetsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "Products" }));
    const productCard = await screen.findByRole("button", { name: "Open asset Hero Bottle" });
    expect(productCard.textContent).toContain("1 linked");

    fireEvent.click(productCard);
    await screen.findByRole("dialog", { name: "Hero Bottle" });
    fireEvent.click(screen.getByRole("button", { name: /Glass Tray/i }));

    await waitFor(() => {
      expect(canonicalApi.listAgentCanvasMyAssets).toHaveBeenLastCalledWith("props");
    });
    await screen.findByRole("dialog", { name: "Glass Tray" });
  });

  it("exposes dedicated Agent chat entries for Characters, Scenes, and Props and sends asset context", async () => {
    render(<AssetsPage />);

    // Characters tab -> Character Agent Chat
    const characterChatBtn = await screen.findByRole("button", { name: "Character Agent Chat" });
    fireEvent.click(characterChatBtn);
    await screen.findByRole("dialog", { name: "Character Designer Agent" });

    fireEvent.change(screen.getByRole("textbox", { name: "Describe what you want to design or refine…" }), {
      target: { value: "Design a cyberpunk barista lead" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() => {
      expect(canonicalApi.sendAssetSpecialistChat).toHaveBeenCalledWith(
        expect.objectContaining({
          role: "character",
          message: "Design a cyberpunk barista lead",
        }),
      );
    });
    expect(await screen.findByText("Here is a tailored character design direction.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Close chat" }));

    // Scenes tab -> Scene Agent Chat
    fireEvent.click(screen.getByRole("tab", { name: "Scenes" }));
    expect(await screen.findByRole("button", { name: "Scene Agent Chat" })).toBeTruthy();

    // Products tab -> no specialist trigger
    fireEvent.click(screen.getByRole("tab", { name: "Products" }));
    expect(screen.queryByRole("button", { name: /Agent Chat/i })).toBeNull();

    // Props tab -> Prop Agent Chat + viewer-level discuss button with asset context
    canonicalApi.listAgentCanvasMyAssets.mockResolvedValueOnce({
      items: [{ ...imageLibraryItem("my", "props"), display_name: "Brass Pocket Watch" }],
    });
    fireEvent.click(screen.getByRole("tab", { name: "Props" }));
    expect(await screen.findByRole("button", { name: "Prop Agent Chat" })).toBeTruthy();

    const propCard = await screen.findByRole("button", { name: "Open asset Brass Pocket Watch" });
    fireEvent.click(propCard);
    await screen.findByRole("dialog", { name: "Brass Pocket Watch" });
    fireEvent.click(screen.getByRole("button", { name: "Chat with Agent" }));

    const propDrawer = await screen.findByRole("dialog", { name: "Prop Designer Agent" });
    expect(propDrawer.textContent).toContain("Brass Pocket Watch");
  });

  it("loads Recommended Assets through the canonical API without catalog polling", async () => {
    render(<AssetsPage />);

    fireEvent.click(screen.getByRole("tab", { name: "Recommended Assets" }));
    await waitFor(() => {
      expect(canonicalApi.listAgentCanvasRecommendedAssets).toHaveBeenCalledWith("characters");
    });
    expect(canonicalApi.listAgentCanvasMyAssets).toHaveBeenCalledTimes(1);
  });

  it("uses the comparison grid for Recommended character assets", async () => {
    canonicalApi.listAgentCanvasRecommendedAssets.mockResolvedValue({
      items: imageLibraryItems("recommended", "characters", 4),
    });

    const { container } = render(<AssetsPage />);

    fireEvent.click(screen.getByRole("tab", { name: "Recommended Assets" }));
    await screen.findByRole("button", { name: "Open asset recommended characters 1" });

    expect(container.querySelector('[data-testid="recommended-character-grid"]')).toBeTruthy();
    expect(container.querySelector(".asset-contact-sheet")).toBeNull();
    expect(container.querySelectorAll(".recommended-character-card")).toHaveLength(4);
  });

  it("keeps Recommended Assets viewable while using their canonical content URL for the original preview", async () => {
    render(<AssetsPage />);

    fireEvent.click(screen.getByRole("tab", { name: "Recommended Assets" }));
    const card = await screen.findByRole("button", { name: "Open asset recommended characters" });
    fireEvent.click(card);

    const dialog = await screen.findByRole("dialog", { name: "recommended characters" });
    expect(dialog.querySelector("img")?.getAttribute("src")).toBe("/api/v2/assets/recommended-characters-asset/content");
    expect(screen.queryByRole("button", { name: "Upload" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Trash" })).toBeNull();
  });

  it("filters canonical list results client-side", async () => {
    render(<AssetsPage />);

    await screen.findByRole("button", { name: "Open asset my characters" });
    fireEvent.change(screen.getByRole("textbox", { name: "Search assets" }), { target: { value: "not present" } });

    expect(screen.getByText("No assets found.")).toBeTruthy();
    expect(canonicalApi.listAgentCanvasMyAssets).toHaveBeenCalledTimes(1);
  });

  it("uses a lead contact sheet cluster before the patterned browse flow", async () => {
    canonicalApi.listAgentCanvasMyAssets.mockResolvedValue({
      items: imageLibraryItems("my", "characters", 10),
    });

    const { container } = render(<AssetsPage />);

    await screen.findByRole("button", { name: "Open asset my characters 1" });
    expect(container.querySelectorAll('[data-gallery-placement="feature"]')).toHaveLength(1);
    expect(container.querySelectorAll('[data-gallery-placement="support"]')).toHaveLength(4);
    expect(container.querySelectorAll('[data-gallery-placement="flow"]')).toHaveLength(5);
    expect(container.querySelector('[data-gallery-size="feature"]')).toBeTruthy();
    expect(container.querySelector('[data-gallery-size="wide"]')).toBeTruthy();
  });

  it("uses a hologram scene gallery for Recommended Assets scenes and keeps original scene previews available", async () => {
    canonicalApi.listAgentCanvasRecommendedAssets.mockResolvedValue({
      items: imageLibraryItems("recommended", "scenes", 5).map((item, index) => ({
        ...item,
        entity_id: `recommended-v1-scene-${String(index + 1).padStart(3, "0")}`,
        tags: ["scenes", index % 2 === 0 ? "night" : "interior"],
      })),
    });

    const { container } = render(<AssetsPage />);

    fireEvent.click(screen.getByRole("tab", { name: "Recommended Assets" }));
    fireEvent.click(screen.getByRole("tab", { name: "Scenes" }));

    await screen.findByRole("button", { name: "Open original scene recommended scenes 1" });
    expect(container.querySelector('[data-testid="recommended-scenes-hologram"]')).toBeTruthy();
    expect(container.querySelector("[data-hologram-scene-option]")).toBeNull();
    expect(screen.queryByRole("tablist", { name: "Recommended scene selection" })).toBeNull();
    expect(container.querySelector(".asset-contact-sheet")).toBeNull();
    expect(screen.getByText("recommended scenes 1", { selector: ".recommended-scenes-hologram__name" })).toBeTruthy();
    expect(container.querySelectorAll("canvas")).toHaveLength(1);
    expect(container.querySelectorAll(".recommended-scenes-hologram__scene")).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "Next hologram scene" }));
    await waitFor(() => {
      expect(screen.getByText("recommended scenes 2", { selector: ".recommended-scenes-hologram__name" })).toBeTruthy();
    });
    const transitionScenes = Array.from(container.querySelectorAll<HTMLImageElement>(".recommended-scenes-hologram__scene"));
    expect(transitionScenes.map((scene) => scene.className)).toEqual([
      "recommended-scenes-hologram__scene is-outgoing is-forward",
      "recommended-scenes-hologram__scene is-incoming is-forward",
    ]);
    expect(container.querySelector(".recommended-scenes-hologram__scene.is-outgoing.is-forward")).toBeTruthy();
    expect(container.querySelector(".recommended-scenes-hologram__scene.is-incoming.is-forward")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Previous hologram scene" }));
    await waitFor(() => {
      expect(screen.getByText("recommended scenes 1", { selector: ".recommended-scenes-hologram__name" })).toBeTruthy();
    });

    fireEvent.click(screen.getByRole("button", { name: "Open original scene recommended scenes 1" }));
    const dialog = await screen.findByRole("dialog", { name: "recommended scenes 1" });
    expect(dialog.querySelector("img")?.getAttribute("src")).toBe("/api/v2/assets/recommended-scenes-asset-1/content");
  });

  it("maps each canonical recommended scene ID to its own transparent hologram asset", async () => {
    canonicalApi.listAgentCanvasRecommendedAssets.mockResolvedValue({
      items: [
        { ...imageLibraryItem("recommended", "scenes"), entity_id: "recommended-v1-scene-001", display_name: "First scene" },
        { ...imageLibraryItem("recommended", "scenes"), entity_id: "recommended-v1-scene-002", display_name: "Second scene" },
      ],
    });

    const { container } = render(<AssetsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "Recommended Assets" }));
    fireEvent.click(screen.getByRole("tab", { name: "Scenes" }));

    await screen.findByRole("button", { name: "Open original scene First scene" });
    const projection = () => container.querySelector<HTMLImageElement>(".recommended-scenes-hologram__scene");
    expect(projection()?.getAttribute("src")).toBe("/assets/hologram/scene-001-multi-view.png");

    fireEvent.click(screen.getByRole("button", { name: "Next hologram scene" }));
    await waitFor(() => {
      expect(container.querySelector<HTMLImageElement>(".recommended-scenes-hologram__scene.is-incoming")?.getAttribute("src")).toBe(
        "/assets/hologram/scene-002-multi-view.png",
      );
    });
  });

  it("keeps the hologram scene stage unclipped and makes its generated scene asset transparent", () => {
    const styles = readFileSync(resolve(process.cwd(), "src/pages/assets.css"), "utf8");
    const sceneSource = readFileSync(resolve(process.cwd(), "src/features/assets/RecommendedSceneHologram.tsx"), "utf8");

    expect(styles).toMatch(/\.recommended-scenes-hologram\s*\{[^}]*overflow:\s*visible/s);
    expect(styles).toMatch(/\.recommended-scenes-hologram__scene\s*\{[^}]*object-fit:\s*contain/s);
    expect(sceneSource).toContain("hologramSceneUrlForAsset");
  });

  it("uses an unframed projection stack without a light cone or thumbnail selector", () => {
    const styles = readFileSync(resolve(process.cwd(), "src/pages/assets.css"), "utf8");
    const stageSource = readFileSync(resolve(process.cwd(), "src/features/assets/HologramStage.tsx"), "utf8");
    const gallerySource = readFileSync(resolve(process.cwd(), "src/features/assets/RecommendedSceneHologram.tsx"), "utf8");

    expect(styles).toMatch(/\.recommended-scenes-hologram__projection-wrap\s*\{[^}]*aspect-ratio:\s*16\s*\/\s*10/s);
    expect(styles).not.toContain(".recommended-scenes-hologram__beam");
    expect(stageSource).not.toContain("HologramBeamCanvas");
    expect(gallerySource).not.toContain("recommended-scenes-hologram__selector");
    expect(styles).toMatch(/\.recommended-scenes-hologram__nav\s*\{[^}]*border:\s*0[^}]*background:\s*transparent/s);
  });

  it("defines paired directional scene transitions", () => {
    const styles = readFileSync(resolve(process.cwd(), "src/pages/assets.css"), "utf8");

    expect(styles).toContain("@keyframes hologram-scene-exit-forward");
    expect(styles).toContain("@keyframes hologram-scene-enter-forward");
    expect(styles).toMatch(/hologram-scene-exit-forward[\s\S]*translateX\(-/);
    expect(styles).toMatch(/hologram-scene-enter-forward[\s\S]*translateX\(/);
  });

  it("supports uploading a product asset with brand, description, and front image", async () => {
    canonicalApi.uploadProductAsset.mockResolvedValue({ entity_id: "entity_prod_1" });
    const createObjectUrlSpy = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:front-preview");
    const revokeObjectUrlSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});

    render(<AssetsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "Products" }));
    const addBtn = await screen.findByRole("button", { name: "Add Product Asset" });
    fireEvent.click(addBtn);

    const dialog = await screen.findByRole("dialog", { name: "Add Product Asset" });
    fireEvent.change(screen.getByLabelText(/Brand/), { target: { value: "AeroBrew" } });
    fireEvent.change(screen.getByLabelText(/Product Description/), {
      target: { value: "Portable 15-bar manual espresso maker." },
    });

    const fileInput = dialog.querySelector<HTMLInputElement>('input[type="file"]');
    expect(fileInput).toBeTruthy();
    const file = new File([new Uint8Array([137, 80, 78, 71])], "front.png", { type: "image/png" });
    fireEvent.change(fileInput!, { target: { files: [file] } });

    fireEvent.click(screen.getByRole("button", { name: "Save Product" }));

    await waitFor(() => {
      expect(canonicalApi.uploadProductAsset).toHaveBeenCalledTimes(1);
    });
    const sentForm = canonicalApi.uploadProductAsset.mock.calls[0]?.[0] as FormData;
    expect(sentForm.get("brand")).toBe("AeroBrew");
    expect(sentForm.get("description")).toBe("Portable 15-bar manual espresso maker.");
    expect(sentForm.get("front_image")).toBe(file);

    createObjectUrlSpy.mockRestore();
    revokeObjectUrlSpy.mockRestore();
  });

  it("supports fetching and saving a product asset from a SKU URL", async () => {
    canonicalApi.scrapeProductSku.mockResolvedValue({
      source_url: "https://shop.example.com/p/novabuds",
      display_name: "NovaBuds Pro",
      brand: "NovaAudio",
      description: "ANC earbuds with 36h battery life.",
      front_image_url: "https://cdn.example.com/novabuds-front.png",
      candidate_image_urls: [
        "https://cdn.example.com/novabuds-front.png",
        "https://cdn.example.com/novabuds-case.png",
      ],
      warnings: [],
    });
    canonicalApi.createProductAssetFromSku.mockResolvedValue({ entity_id: "entity_prod_sku" });

    render(<AssetsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "Products" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add Product Asset" }));
    fireEvent.click(screen.getByRole("tab", { name: "Import from SKU URL" }));

    fireEvent.change(screen.getByLabelText("SKU URL"), {
      target: { value: "https://shop.example.com/p/novabuds" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Fetch Info" }));

    await waitFor(() => {
      expect(canonicalApi.scrapeProductSku).toHaveBeenCalledWith({
        url: "https://shop.example.com/p/novabuds",
      });
    });
    expect((screen.getByLabelText(/Brand/) as HTMLInputElement).value).toBe("NovaAudio");
    expect((screen.getByLabelText(/Product Description/) as HTMLTextAreaElement).value).toBe(
      "ANC earbuds with 36h battery life.",
    );

    fireEvent.click(screen.getByRole("button", { name: "Save Product" }));
    await waitFor(() => {
      expect(canonicalApi.createProductAssetFromSku).toHaveBeenCalledWith({
        sku_url: "https://shop.example.com/p/novabuds",
        brand: "NovaAudio",
        display_name: "NovaBuds Pro",
        description: "ANC earbuds with 36h battery life.",
        front_image_url: "https://cdn.example.com/novabuds-front.png",
      });
    });
  });

  it("displays product brand, description, and SKU link in the asset viewer", async () => {
    canonicalApi.listAgentCanvasMyAssets.mockResolvedValue({
      items: [
        {
          ...imageLibraryItem("my", "products"),
          display_name: "NovaBuds Pro",
          description: "ANC earbuds with 36h battery life.",
          metadata: {
            brand: "NovaAudio",
            sku_url: "https://shop.example.com/p/novabuds",
            ingest_mode: "sku_url",
          },
        },
      ],
    });

    render(<AssetsPage />);
    fireEvent.click(screen.getByRole("tab", { name: "Products" }));
    fireEvent.click(await screen.findByRole("button", { name: "Open asset NovaBuds Pro" }));

    const dialog = await screen.findByRole("dialog", { name: "NovaBuds Pro" });
    expect(dialog.textContent).toContain("Brand: NovaAudio");
    expect(dialog.textContent).toContain("ANC earbuds with 36h battery life.");
    const link = dialog.querySelector<HTMLAnchorElement>('a[href="https://shop.example.com/p/novabuds"]');
    expect(link).toBeTruthy();
  });

  it("does not retain retired standalone asset-library route dependencies", () => {
    const source = readFileSync(resolve(process.cwd(), "src/pages/AssetsPage.tsx"), "utf8");

    expect(source).not.toContain("useV2AssetLibrary");
    expect(source).not.toContain("useRecommendedCatalog");
    expect(source).not.toContain("recommendedCatalogStatus");
    expect(source).not.toContain("/asset-library/");
    expect(source).not.toContain("catalogs/recommended/status");
  });
});
