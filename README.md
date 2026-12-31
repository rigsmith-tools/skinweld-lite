<p align="center"><a href="https://rigsmith.itch.io/skinweld"><img src="images/join-two-meshes-blender-shape-keys.gif" alt="A man with horns in Blender frowns. Before, the horns are stuck on. With SkinWeld the skin runs into the horns and moves with the face" width="100%"></a><br><sub>Made with <b>SkinWeld</b>, the full version. He frowns, and the skin around the horns goes with him.</sub></p>

# How do you join two meshes in Blender without a visible seam?

Push one mesh a little into the other, cut both along the line where they meet, and put a rounded strip of new faces between the two edges. **SkinWeld Lite does that with one button, free.** By hand it takes Edit Mode, two clean edge loops and Bridge Edge Loops.

<p align="center">
<a href="https://github.com/rigsmith-tools/skinweld-lite/releases/latest"><img src="images/button-lite.png" alt="Download SkinWeld Lite, free" height="50"></a>
&nbsp;
<a href="https://rigsmith.itch.io/skinweld"><img src="images/button-full.png" alt="Get SkinWeld, the full version" height="50"></a>
</p>

Blender 4.5 to 5.3. GPL-3.0-or-later. No account, no time limit.

## Free, and yours to keep

- Welds one part onto one body: a horn, an ear, an arm, a tail.
- Smooth, rounded transition, one closed mesh. Works on meshes of any size.
- **Look First** draws the weld in green on your model. Move the mouse to change the width, click to weld.
- Works on a copy. Your two parts are hidden, not changed.
- If the parts don't fit, one plain sentence says why.

<p align="center"><img src="images/join-a-horn-to-a-head-in-blender.gif" alt="A head with two horns in Blender. The left horn first stands as its own mesh in the head, then it grows out of the skin as one mesh" width="440"><br><sub>The sample inside the add-on, before and after one press: 219 new faces, no gap.</sub></p>

## Three steps

1. Download `skinweld_lite-0.4.0.zip` from **Releases**, don't unzip it. In Blender: **Edit > Preferences > Get Extensions**, the arrow at the top right, **Install from Disk**.
2. Push the part a little into the body. Click the part, then hold **Shift** and click the body.
3. Press **N**, open the **SkinWeld** tab, press **Weld One Part**.

No model at hand? **Open the Sample** brings a head and two horns.

## Now make him frown.

The Lite gives you a clean, still copy. Great for a sculpture or a print. **But your character has a face, a rig and a scene waiting for him.**

**SkinWeld** grows the horn into the living character. Our test avatar had 43 shape keys before. It has 43 after. He frowns, the skin moves right up to the horn, and the arm bends like it was always there. All parts, one press.

<p align="center"><a href="https://rigsmith.itch.io/skinweld"><img src="images/lite-or-full.png" alt="SkinWeld Lite, free: One part onto one body; Smooth join, no gap, any mesh size; See the weld before you press. SkinWeld, the full version: Rig, shape keys, weights and UVs stay; All parts in one press; Horns, ears, tail: 8 parts included; Move a part and join again, any time" width="100%"></a></p>

<p align="center"><a href="https://rigsmith.itch.io/skinweld"><img src="images/keep-shape-keys-when-joining-meshes-blender.jpg" alt="Horns joined to a face in Blender, the Frown shape key works before and after" width="100%"></a></p>

<table><tr><td width="50%"><a href="https://rigsmith.itch.io/skinweld"><img src="images/attach-arm-to-body-blender-keep-weights.jpg" alt="A stone arm joined to a body in Blender is raised without a break"></a></td><td width="50%"><a href="https://rigsmith.itch.io/skinweld"><img src="images/horns-ears-tail-parts-blender.jpg" alt="Eight starter parts for Blender characters: horns, spike, ear, fin, tail, claw, armor plate"></a></td></tr></table>

<p align="center">
<a href="https://github.com/rigsmith-tools/skinweld-lite/releases/latest"><img src="images/button-lite.png" alt="Download SkinWeld Lite, free" height="50"></a>
&nbsp;
<a href="https://rigsmith.itch.io/skinweld"><img src="images/button-full.png" alt="Get SkinWeld, the full version" height="50"></a>
</p>

## Limits of the Lite

- The result is a still copy for a sculpture, a print or a render. It has no rig, no shape keys and no UV maps, and textures turn into plain clay.
- One part at a time.
- The parts must cross all the way round. A part that goes through two layers, such as a shirt over skin, is refused.

## Questions

### Why does Ctrl+J leave a seam?

**Ctrl+J** puts two meshes into one object, but it connects nothing. The horn still ends inside the head, and the light breaks at that line. The faces between them have to be made.

### Can I use a Boolean modifier instead?

Yes, for a hard cut on a mesh without shape keys. A Union leaves a sharp line and often long thin triangles. On a mesh with shape keys Blender refuses to apply it: "Modifier cannot be applied to a mesh with shape keys" (checked in 4.5, 5.2 and 5.3).

### How do I do it by hand?

Join the two with **Ctrl+J**. In Edit Mode delete the faces inside, so that both sides have one open edge loop facing the other. Select both loops, then **Edge > Bridge Edge Loops**. Smooth the new faces. Shape keys that were there stay, but the new area needs a look in every one of them.

### Can the face still move after joining?

Not with the Lite, its copy is still. The full version keeps every shape key, the weights and the UVs, and welds several parts in one press: [SkinWeld for Blender](https://rigsmith.itch.io/skinweld).

## Something doesn't work?

Open an issue with your Blender version, a picture and the sentence from the panel.

Buttons with a lock belong to the full version. A click shows what it does. The same window opens after a weld, Esc closes it.

The code was written with the help of AI and tested in Blender 4.5, 5.2 and 5.3 on Windows, macOS and Linux. License: GPL-3.0-or-later, the whole source is here.
