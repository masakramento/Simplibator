StudioGame | Unreal Engine 5.9 | Experimental editor bridge

Extract this entire folder to a new short local path. Keep the ZIP as the
original. Open StudioGame.uproject in Unreal Editor 5.9. For a source build,
open it from the editor project browser. Create a Basic level with a floor,
move the PlayerStart away from the origin, and save it under a new name.

The optional playable variant includes StudioGame C++ sources. Compile
StudioGameEditor for your engine and host platform before opening. On Windows,
use the engine Build.bat with StudioGameEditor Win64 Development and pass
the absolute .uproject path as -Project. Use the same build settings as the
engine. The editor-only variant requires no project C++ compilation.

Tools > Import Studio character reads Studio/Character.glb and verifies the
digest in Studio/manifest.json. The editor uses Interchange to create a mesh,
skeleton and animation under Content/Simplibator. Do not mix exports in one
directory. A repeated import reopens the existing assets instead of replacing
them. The receipt is in Saved/Simplibator/Imported.json. Preserve that file.

Tools > Preview Studio motion opens the sequence. Check scale, bone mapping,
duration and deformation. Tools > Place animated copy places one actor at the
origin and selects it. Press F to frame it. Move that copy, save the level as
a new map, then use Play or Simulate. Undo affects the placed instance.
For the playable variant, move with WASD, arrows or the left stick, look with
mouse or right stick, jump with Space or A and sprint with Shift or left stick
click. On touchscreens drag on the left to move, swipe on the right to look
and double-tap the right to jump. The supplied motion is a single sequence.
Tune the placed mesh alignment to your character before packaging.
Set that map as your game default before packaging. The original Entry map is
only a starting point. For an existing game use Unreal's Migrate command to
copy the saved assets with their dependencies into its Content folder.

The plugin is editor-only. This is a source project, not a packaged game.
Desktop and mobile are starting graphics settings. Android and iOS still
need their platform tools, device testing, signing and separate packages.
No external upload, service login or automatic motion processing is used.
The project includes the selected mesh and motion. Check rights before sharing.
