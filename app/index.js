import { parseStravaJson } from '../utils/strava-id.js';
import express from 'express';
import bodyParser from 'body-parser';
import cors from 'cors';
import { constants, processEvent } from '../utils/index.js';
import { loadPublicAchievements } from '../utils/public-achievements.js';

const app = express();
app.use(cors({ optionsSuccessStatus: 200 }));
app.use(express.static('app/public'));
// Parse the original webhook bytes before any integer can be rounded.

// Public, read-only achievements feed. No Strava credentials or private activity data.
app.get('/api/achievements', async (_req, res) => {
  try {
    const data = await loadPublicAchievements();
    res.set('Cache-Control', 'public, max-age=300');
    res.json(data);
  } catch (error) {
    console.error('Unable to load achievements:', error);
    res.status(503).json({ error: 'Achievements temporarily unavailable' });
  }
});

// ROUTES
app.get("/", function (req, res) {
  res.sendFile(__dirname + '/views/index.html');
});

app.post('/webhook', bodyParser.text({ type: 'application/json' }), (req, res, next) => {
  try {
    req.body = parseStravaJson(req.body);
    if (!req.body || typeof req.body !== 'object' || Array.isArray(req.body))
      return res.sendStatus(400);
  } catch { return res.sendStatus(400); }
  next();
}, processEvent);

app.get('/webhook', (req, res, next) => {
  console.log('Webhook GET Request')
  const mode = req.query['hub.mode'];
  const token = req.query['hub.verify_token'];
  const challenge = req.query['hub.challenge'];
  if (mode && token) {
    // Verifies that the mode and token sent are valid
    if (mode === 'subscribe' && token === constants.VERIFY_TOKEN) {
      // Responds with the challenge token from the request
      console.log('WEBHOOK_VERIFIED');
      res.json({ "hub.challenge": challenge });
    } else {
      // Responds with '403 Forbidden' if verify tokens do not match
      res.sendStatus(403);
    }
  }
  next();
});

const listener = app.listen(process.env.PORT, '127.0.0.1', () => {
  console.log('App is listening on port ' + listener.address().port);
});
