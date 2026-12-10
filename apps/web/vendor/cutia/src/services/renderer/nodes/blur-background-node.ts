import type { CanvasRenderer } from "../canvas-renderer";
import { BaseNode } from "./base-node";

export type BlurBackgroundNodeParams = {
	blurIntensity: number;
	contentNodes: BaseNode[];
};

export class BlurBackgroundNode extends BaseNode<BlurBackgroundNodeParams> {
	private blurIntensity: number;
	private contentNodes: BaseNode[];
	private cachedCanvas: OffscreenCanvas | HTMLCanvasElement | null = null;
	private cachedCtx:
		| OffscreenCanvasRenderingContext2D
		| CanvasRenderingContext2D
		| null = null;

	constructor(params: BlurBackgroundNodeParams) {
		super(params);
		this.blurIntensity = params.blurIntensity;
		this.contentNodes = params.contentNodes;
	}

	private getOffscreenSurface(width: number, height: number): {
		canvas: OffscreenCanvas | HTMLCanvasElement;
		ctx: OffscreenCanvasRenderingContext2D | CanvasRenderingContext2D;
	} {
		if (this.cachedCanvas && this.cachedCtx) {
			if (this.cachedCanvas.width !== width || this.cachedCanvas.height !== height) {
				this.cachedCanvas.width = width;
				this.cachedCanvas.height = height;
			} else {
				this.cachedCtx.clearRect(0, 0, width, height);
			}
			return { canvas: this.cachedCanvas, ctx: this.cachedCtx };
		}

		let offscreen: OffscreenCanvas | HTMLCanvasElement;
		let offscreenCtx:
			| OffscreenCanvasRenderingContext2D
			| CanvasRenderingContext2D;

		try {
			offscreen = new OffscreenCanvas(width, height);
			const ctx = offscreen.getContext("2d");
			if (!ctx) {
				throw new Error("failed to get offscreen canvas context");
			}
			offscreenCtx = ctx;
		} catch {
			offscreen = document.createElement("canvas");
			offscreen.width = width;
			offscreen.height = height;
			const ctx = offscreen.getContext("2d");
			if (!ctx) {
				throw new Error("failed to get canvas context");
			}
			offscreenCtx = ctx;
		}

		this.cachedCanvas = offscreen;
		this.cachedCtx = offscreenCtx;
		return { canvas: offscreen, ctx: offscreenCtx };
	}

	async render({
		renderer,
		time,
	}: {
		renderer: CanvasRenderer;
		time: number;
	}): Promise<void> {
		const { canvas: offscreen, ctx: offscreenCtx } = this.getOffscreenSurface(
			renderer.width,
			renderer.height,
		);

		const originalContext = renderer.context;
		renderer.context = offscreenCtx;

		for (const node of this.contentNodes) {
			await node.render({ renderer, time });
		}

		renderer.context = originalContext;

		const zoomScale = 1.4;
		const scaledWidth = renderer.width * zoomScale;
		const scaledHeight = renderer.height * zoomScale;
		const offsetX = (renderer.width - scaledWidth) / 2;
		const offsetY = (renderer.height - scaledHeight) / 2;

		renderer.context.save();
		renderer.context.filter = `blur(${this.blurIntensity}px)`;
		renderer.context.drawImage(
			offscreen as CanvasImageSource,
			offsetX,
			offsetY,
			scaledWidth,
			scaledHeight,
		);
		renderer.context.restore();
	}
}
