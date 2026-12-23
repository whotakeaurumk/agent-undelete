Output demo/demo.gif
Set Shell bash
Set FontSize 20
Set Width 1200
Set Height 640
Set Padding 24
Set TypingSpeed 45ms
Hide
Type "python demo/make_demo.py /tmp/me && cd /tmp/me && export CLAUDE_CONFIG_DIR=/tmp/me/home CODEX_HOME=/tmp/me/none PS1='$ ' && clear"
Enter
Sleep 2s
Show
Type "agent-undelete lost"
Enter
Sleep 4s
Type "agent-undelete scan blog/drafts --files"
Enter
Sleep 5s
Type "agent-undelete recover blog/drafts --out saved"
Enter
Sleep 4s
Type "cat saved/files/ideas.md"
Enter
Sleep 5s
