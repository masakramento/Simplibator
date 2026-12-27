"""Register fixed commands only. Importing assets always requires a user action."""
import unreal


def register_motion_tools():
    menus = unreal.ToolMenus.get()
    tools = menus.extend_menu("LevelEditor.MainMenu.Tools")
    for action, label, tip in (
        ("import_character", "Import Studio character", "Import the character and saved motion into a new content folder."),
        ("open_motion", "Preview Studio motion", "Open the imported animation in the animation editor."),
        ("place_copy", "Place animated copy", "Add one actor at the world origin. Undo removes just that copy."),
    ):
        entry = unreal.ToolMenuEntry(name="Simplibator_" + action,
                                     type=unreal.MultiBlockType.MENU_ENTRY)
        entry.set_label(label)
        entry.set_tool_tip(tip)
        entry.set_string_command(unreal.ToolMenuStringCommandType.PYTHON, "",
                                 "import simplibator_motion as sm; sm." + action + "()")
        tools.add_menu_entry("Simplibator", entry)
    menus.refresh_all_widgets()


if (unreal.is_editor() and hasattr(unreal, "ToolMenus") and
        "-run=" not in unreal.SystemLibrary.get_command_line().casefold()):
    register_motion_tools()
