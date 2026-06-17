import os
import sys
import argparse
import subprocess

def merge_project(project_name):
    workspace = os.path.join(os.getcwd(), 'workspace', 'projects', project_name)
    if not os.path.exists(workspace):
        print(f"[AGENT MERGER] Project {project_name} not found.")
        return

    # Find all chapters
    chapters = []
    for item in os.listdir(workspace):
        if item.startswith('chapter_') and os.path.isdir(os.path.join(workspace, item)):
            try:
                num = int(item.split('_')[1])
                chapters.append((num, os.path.join(workspace, item)))
            except ValueError:
                pass
    
    chapters.sort(key=lambda x: x[0])
    
    # Collect final videos
    valid_videos = []
    missing_chapters = []
    
    for num, chap_dir in chapters:
        final_vid = os.path.join(chap_dir, 'final_video.mp4')
        if os.path.exists(final_vid):
            valid_videos.append(final_vid)
        else:
            missing_chapters.append(num)
            
    if missing_chapters:
        print(f"[AGENT MERGER] WARNING: Missing compiled videos for chapters: {missing_chapters}")
        
    if not valid_videos:
        print(f"[AGENT MERGER] Error: No compiled videos found to merge.")
        return
        
    # Create merge list
    list_file = os.path.join(workspace, 'merge_list.txt')
    with open(list_file, 'w', encoding='utf-8') as f:
        for vid in valid_videos:
            f.write(f"file '{vid}'\n")
            
    output_file = os.path.join(workspace, f"{project_name}_full_recap.mp4")
    
    cmd = [
        'ffmpeg', '-y', '-f', 'concat', '-safe', '0', 
        '-i', list_file, '-c', 'copy', output_file
    ]
    
    print(f"[AGENT MERGER] Running: {' '.join(cmd)}")
    subprocess.run(cmd)
    print(f"[AGENT MERGER] Successfully merged into {output_file}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', required=True)
    args = parser.parse_args()
    merge_project(args.project)
