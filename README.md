# MYN-FaceRig
A Blender addon that builds an on-screen control panel (sliders and 2D pads) for your mesh's shape keys. Move a knob in the viewport and the shape keys follow.

## Install

1. Download the zip file from `Release` page.
2. In Blender: `Edit > Preferences > Add-ons > Install...`, select the zip file, and enable "MYN-FaceRig".
3. Open the 3D Viewport sidebar (N) and find the `FaceRig` tab.

## Tested Environment

- Blender 5.2+

## Quick Start

1. **Create a rig**: click **New Face Rig**. (Already have one in the file, or appended one? Click **Detect / Read Face Rig**.)
2. **Set the target mesh**: in **Target Mesh**, pick your mesh (it must have shape keys) and click **Set Target Mesh**.
3. **Add a group**: in **Groups**, type a name (e.g. `Mouth`), choose a column, click **Add Group**.
4. **Add controls**: pick shape keys in **Add Slider** or **Add 2D Pad** and click the Add button. Controls go into the active group.
5. **Use it**: select the rig, enter **Pose Mode**, and drag the knobs.

## Panel Sections

**Transform**
- Edit the panel title, location, rotation and scale.
- **Show Panel Background** toggles the dark backdrop.
- **Show / Hide Panel** hides or shows the whole rig (controls, labels, tracks, background).

**Groups**
- Groups organize controls into columns on the panel.
- **Add / Rename / Remove Group**. Removing a group also deletes every control inside it.
- Use the arrows on each group (in **Controls**) to move it up/down or to another column.

**Add Slider**
- **One Side**: slider goes 0 to 1 and drives one shape key.
- **Two Side**: slider goes -1 to 1 and drives two shape keys (`+` and `-`).
- Choose Horizontal or Vertical.
- Optional: custom bone name, custom label (empty = uses the shape key name).

**Add 2D Pad**
- A square pad driving up / down / left / right shape keys. Fill in any of the four.

**Controls**
- Edit a control's label, or change its group.
- Move controls up/down inside a group, or remove them with the X button.
- **Rebuild Panel Layout**: re-positions everything and resizes the background. Press it after editing labels.
- **Validate Rig**: reports controls whose shape keys were renamed or deleted on the mesh.

**Preset**
- **Export**: saves groups, controls, and shape key assignments to a `.json` file.
- **Import**: loads a preset onto the current rig and target mesh.
  - *Replace Existing Controls*: clears the current controls first.
  - *Find / Replace*: fix shape key names that changed (e.g. a different mesh prefix).
  - Shape keys missing from the target mesh are listed in the file browser sidebar and skipped on import.

## Basic Workflow

**1. Prepare**
- Have a mesh with shape keys (e.g. `mouth_open`, `smile_L`, `brow_up`).
- Open the 3D Viewport, press **N**, and go to the **FaceRig** tab.

**2. Create the rig**
1. Click **New Face Rig**.
2. In **Target Mesh**, pick your mesh and click **Set Target Mesh**.

**3. Organize with groups**
1. In **Groups**, type a name (`Mouth`, `Brows`, `Eyes`...).
2. Set a column number (0 = left-most) and click **Add Group**.
3. Repeat for each facial area.

**4. Add controls**
1. Click a group in the list to make it active.
2. Add a control:
   - **Add Slider**: choose One Side or Two Side, pick Horizontal or Vertical, choose the shape key(s), click **Add Slider Control**.
   - **Add 2D Pad**: pick Up / Down / Left / Right shape keys, click **Add 2D Pad Control**.
3. Switch the active group and repeat.

**5. Tidy the panel**
1. Open **Controls**.
2. Edit labels, reorder controls (up/down arrows), reorder groups, or shift groups to another column.
3. Press **Rebuild Panel Layout** after editing labels.
4. Adjust the title, position, rotation, and scale in **Transform**.

**6. Check it**
1. Click **Validate Rig** to catch missing or renamed shape keys.
2. Select the rig, enter **Pose Mode**, and drag the green knobs to test.

**7. Save and reuse**
1. In **Preset**, click **Export** to save a `.json` file.
2. On another character: create a rig, set its target mesh, click **Import**.
3. If shape key names differ, use **Find / Replace** in the import dialog (e.g. `OldChar_` -> `NewChar_`).
4. Check the missing-key list in the sidebar, then import.

**Quick Summary**
New Face Rig -> Set Target Mesh -> Add Groups -> Add Sliders / Pads -> Rebuild Layout -> Validate -> Pose and animate -> Export Preset

## Tips

- Removing a control deletes its bone, drivers, track and label, and resets its shape keys to 0.
- If a shape key is renamed after a control was made, its driver will break. Run **Validate Rig** to find these.
- Layout updates automatically when you add, move, or remove things. Only label edits need a manual **Rebuild Panel Layout**.
- You can edit the title text directly in the viewport; it is picked up on the next rebuild.

## Troubleshooting

| Problem | Fix |
|---|---|
| "No face rig selected" | Click **New Face Rig** or **Detect / Read Face Rig**. |
| "Target mesh is missing or has no shape keys" | Pick a mesh with shape keys and click **Set Target Mesh**. |
| "No group yet" | Add a group in **Groups** first. |
| Preset skipped some controls | Their shape keys aren't on the target mesh. Use Find / Replace on import. |
| Knobs don't move shape keys | Run **Validate Rig**; check the shape key names still exist. |

## Why this Add-on exist

- At around August 2026, I'm tired of spending hours to setup a face-rig for MMDs, I want to speed up the progress, so I turn the whole long process into an add-on that only require clicking few buttons. 
- Huge Credit: I get the idea from [Muhammad Farhani](https://www.youtube.com/@farhanimuhammad), It made a video that teach you how to make a facerig with existed shape-keys, without the video, the add-on would not exist.

If you have any problems or ideas for the add-on, feel free to make issues or contact me!
