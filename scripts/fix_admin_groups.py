grp = env.ref('account.group_account_user')
grp_manager = env.ref('account.group_account_manager')
admin_id = 2
for gid in [grp.id, grp_manager.id]:
    env.cr.execute(
        "INSERT INTO res_groups_users_rel (gid, uid) VALUES (%s, %s) ON CONFLICT DO NOTHING",
        (gid, admin_id)
    )
env.cr.commit()
print("DONE - added admin to:", grp.full_name, "|", grp_manager.full_name)
