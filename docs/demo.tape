# Records docs/demo.gif with https://github.com/charmbracelet/vhs
#
#   docker run -d -p 127.0.0.1:3000:3000 bkimminich/juice-shop:v20.5.0
#   an intercepting proxy on 127.0.0.1:8080
#   vhs docs/demo.tape

Output docs/demo.gif

Require jsveil

Set Shell bash
Set FontSize 16
Set Width 1280
Set Height 720
Set Padding 18
Set Theme "Catppuccin Mocha"
Set TypingSpeed 25ms
Set Framerate 20

Hide
Type "cd $(mktemp -d); PS1='\[\e[1;32m\]$\[\e[0m\] '; clear" Enter
Sleep 500ms
Show

Type "jsveil scan http://localhost:3000 -o out --limit 15"
Sleep 400ms
Enter
Sleep 7500ms

Type "clear" Enter
Type "jsveil replay out/report.json --delay 0 | grep -E 'admin|user|products|answered'"
Sleep 400ms
Enter
Sleep 3500ms
