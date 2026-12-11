-- 在 Mac mini 上运行：把一个视频导入"照片"App 的指定相簿（没有就新建）
-- 用法: osascript import_photos.applescript <相簿名> <视频路径>
on run argv
	set albumName to item 1 of argv
	set f to POSIX file (item 2 of argv) as alias
	with timeout of 600 seconds
		tell application "Photos"
			if not (exists album albumName) then make new album named albumName
			set imported to import {f} into album albumName skip check duplicates false
			return (count of imported) as text
		end tell
	end timeout
end run
