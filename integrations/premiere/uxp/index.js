/* UXP 25.6+. This importer deliberately makes no undocumented timeline calls. */
const premiere = require('premierepro');
const pick = document.getElementById('pick');
const result = document.getElementById('result');

pick.addEventListener('click', async () => {
    if (pick.disabled) return;
    pick.disabled = true;
    try {
        const project = await premiere.Project.getActiveProject();
        if (!project) throw Error('请先打开一个项目。');
        const fs = require('uxp').storage.localFileSystem;
        const file = await fs.getFileForOpening({types: ['srt'], allowMultiple: false});
        if (!file) { result.textContent='已取消，没有导入。';return; }
        if (!file.nativePath || !/\.srt$/i.test(file.name)) throw Error('请选择本机的 SRT 字幕。');
        const prev = await premiere.Project.getActiveProject();
        if (!prev || (project.guid && String(project.guid) !== String(prev.guid)) ||
            (project.path && project.path !== prev.path)) throw Error('已切换项目，请再次选择。');
        const bin = (await project.getInsertionBin()) || (await project.getRootItem());
        const ok = await project.importFiles([file.nativePath], true, bin, false);
        if (!ok) throw Error('导入失败，请检查字幕格式或直接把 SRT 拖进项目。');
        result.textContent = '已导入 '+file.name+'。请将它拖到时间线的素材起点。';
    } catch (error) {
        result.textContent = error.message || '请检查项目和文件。';
    } finally {
        pick.disabled = false;
    }
});
