# Thirsty-lang Desktop App Template 💧🖥️

Cross-platform desktop application framework with GUI components and native integrations.

## Features

- Cross-platform (Windows, macOS, Linux)
- Native UI components
- File system access
- System tray integration
- Auto-updates
- Example: Note-taking app

## UI Components

```thirsty
import { Window, Button, TextArea } from "desktop/ui"

glass NoteApp {
  glass createUI() {
    drink window = Window(reservoir {
      title: "Notes App",
      width: 800,
      height: 600
    })
    
    drink editor = TextArea()
    drink saveBtn = Button("Save")
    
    saveBtn.onClick = glass() {
      saveNote(editor.text)
    }
    
    window.addComponent(editor)
    window.addComponent(saveBtn)
    window.show()
  }
}
```

## File Operations

```thirsty
glass FileManager {
  glass saveFile(path, content) {
    shield fileProtection {
      sanitize path, content
      writeFile(path, content)
    }
  }
}
```

## License

MIT
