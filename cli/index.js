#!/usr/bin/env node

import { Command } from 'commander';
import { updateStarredActivitiesToWUCD, makeActivitiesPublic } from '../utils/index.js';
const program = new Command();

program
  .name('cli')
  .description('CLI to perform various updates to my Strava account');

program.command('wu-cd')
  .description('Changes activities with names ending with ** or *** to applicable warmup and cooldown descriptions')
  .argument('[num]', 'Number of activities to analyze')
  .action(updateStarredActivitiesToWUCD);

program.command('make-public')
  .description('Changes activities with viewable status "only_me" to "followers_only"')
  .argument('[num]', 'Number of activities to analyze')
  .action(makeActivitiesPublic);

program.command('fitness-download')
  .description('Download private activity data for fitness analysis')
  .option('--month <month>', 'Calendar month YYYY-MM')
  .option('--from <date>', 'First date YYYY-MM-DD')
  .option('--through <date>', 'Last date YYYY-MM-DD inclusive')
  .option('--days <number>', 'Trailing days including today (default 31)')
  .option('--refresh', 'Redownload cached details and streams')
  .action(async options => {
    const { downloadActivities } = await import('../scripts/fitness-analysis/download-activities.js');
    await downloadActivities(options);
  });

program.parseAsync().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});