"""检测器：MakeIndex / Xindy 判断。"""

from pathlib import Path

from pytexmk.base.i18n import set_language

from ..tools.indextools import INDEX_REGISTRY

_ = set_language("detection")


class DetectorIndexMixin:
    def _index_changed_judgment(self, index_aux_content_dict_old, index_aux_infile, index_aux_outfile):
        """判断单次索引是否需要重跑。

        规则（顺序很重要）：
            1. 输入文件（.nlo/.glo/.idx）不存在 → 没有可索引内容，返回 False
            2. 输出文件（.nls/.gls/.ind）不存在 → 索引从未生成，需要重跑
            3. 输入内容与快照不同 → 需要重跑
            4. 其余 → 无需重跑

        历史实现把"输出文件缺失"和"输入文件缺失"合并处理，导致输入文件
        尚未生成时也返回 True，使 idx 维度长期非零、循环无法收敛。
        入参是完整文件名（如 ``author.idx`` / ``main.nlo``），命名索引与
        jobname 不同的主干因此也能正确判定。
        """
        infile_path = self._locate_named(index_aux_infile)
        outfile_path = self._locate_named(index_aux_outfile)
        if not infile_path.exists():
            return False
        if not outfile_path.exists():
            return True
        file_content = self._cached_text(infile_path)
        # 用 .get() 而非 dict[key]，避免快照/检测触发条件不一致导致 KeyError
        return index_aux_content_dict_old.get(index_aux_infile, "") != file_content

    def index_judgment(self, index_aux_content_dict_old):
        """检测阶段：统一遍历注册表，为命中的系统决定是否需要重跑索引。"""
        run_index_list_cmd: list[list[str]] = []

        # 一次性读 .aux + .log，供所有规则的 trigger / discover 复用
        main_aux = ""
        aux_path = self._locate(".aux")
        if aux_path.exists():
            main_aux = self._cached_text(aux_path)
        log_content = self._read_aux_like(".log")

        for rule in INDEX_REGISTRY:
            # bib2gls 下 glossaries 的条目由 biber 处理，跳过 makeindex/xindy 调用
            if self.bib2gls_mode and rule.name == "glossaries":
                continue
            if not rule.trigger(self.jobname, main_aux, Path(self.auxdir)):
                continue
            for spec in rule.discover(self.jobname, main_aux, log_content, Path(self.auxdir)):
                make_index = self._index_changed_judgment(
                    index_aux_content_dict_old,
                    spec.in_name(self.jobname),
                    spec.out_name(self.jobname),
                )
                if make_index:
                    command = rule.cmd_builder(self.jobname, spec, self.index_options)
                    # makeglossaries 一次处理全部类型；相同命令只保留一条
                    if command not in run_index_list_cmd:
                        run_index_list_cmd.append(command)

        return run_index_list_cmd
