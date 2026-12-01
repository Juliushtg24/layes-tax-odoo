# -*- coding: utf-8 -*-
from . import models


def post_init_hook(env):
    env['l10n_id_layes.payroll.component']._create_defaults()
