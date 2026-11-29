/**
 * Entry point for the lazy vendor-graph-3d esbuild bundle.
 *
 * Bundles 3d-force-graph and three-spritetext together so both share a single
 * Three.js instance, exposing window.ForceGraph3D and window.SpriteText for
 * frontend/static/js/graph-3d.js without any external CDN requests.
 */
import ForceGraph3D from '3d-force-graph';
import SpriteText from 'three-spritetext';

if (typeof window !== 'undefined') {
  window.ForceGraph3D = ForceGraph3D;
  window.SpriteText = SpriteText;
}
