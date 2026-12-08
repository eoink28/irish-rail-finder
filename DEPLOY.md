# Deploying Irish Rail Finder to Azure

The app runs on one Ubuntu virtual machine with Docker. Four containers run on it:

- **db**: PostgreSQL with PostGIS
- **web**: Django on gunicorn
- **collector**: saves every train's delay once a minute
- **caddy**: gets a free https certificate and passes requests on to Django

Only ports 22 (SSH), 80 and 443 are open. The database is never reachable from the internet.


## 1. Create the virtual machine

In the Azure portal, go to **Virtual machines**, then **Create**, then **Azure virtual machine**.

- **Resource group:** create a new one, for example `irish-rail-finder`
- **Virtual machine name:** `irish-rail-finder`
- **Region:** Belgium Central (the Azure for Students policy only allows a few regions, and this one had the size free)
- **Image:** Ubuntu Server 24.04 LTS
- **Size:** Standard_B2ls_v2 (2 CPUs, 4 GB memory)
- **Authentication:** SSH public key. Let Azure make a new key pair and download the `.pem` file when it asks. Keep it safe, it can't be downloaded again.
- **Username:** `azureuser`
- **Inbound ports:** tick SSH (22), HTTP (80) and HTTPS (443)

Click **Review + create**, then **Create**.


## 2. Give it a web address

The https certificate needs a name, not just an IP address.

1. Open the VM's **Overview** page.
2. Next to **DNS name**, click **Not configured**.
3. Enter a label, for example `irishrail`, and save.

The address is now something like `irishrail.belgiumcentral.cloudapp.azure.com`. This guide calls it `YOUR_ADDRESS`.


## 3. Connect to it

On the Mac, in Terminal:

```
chmod 400 ~/Downloads/irish-rail-finder_key.pem
ssh -i ~/Downloads/irish-rail-finder_key.pem azureuser@YOUR_ADDRESS
```

Type `yes` the first time it asks about the fingerprint.


## 4. Install Docker

On the VM:

```
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker azureuser
exit
```

Then connect again with the same `ssh` command, so the new group takes effect. Check it works:

```
docker run --rm hello-world
```


## 5. Get the code

```
git clone https://github.com/eoink28/irish-rail-finder.git
cd irish-rail-finder
```

If the repo is private, make it public for now, or clone with a GitHub personal access token as the password.


## 6. Make the .env file

```
cp .env.example .env
nano .env
```

Change these lines. Use your own password and secret key, and never commit this file.

```
POSTGRES_PASSWORD=a-long-random-password
DJANGO_SECRET_KEY=a-long-random-key
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=YOUR_ADDRESS
DJANGO_SECURE_COOKIES=True
SITE_ADDRESS=YOUR_ADDRESS
DJANGO_CSRF_TRUSTED_ORIGINS=https://YOUR_ADDRESS
```

To make a random key, run this and copy the result:

```
python3 -c "import secrets; print(secrets.token_urlsafe(50))"
```

Save with Ctrl+O, Enter, then leave with Ctrl+X.


## 7. Start everything

```
docker compose -f docker-compose.prod.yml up -d --build
```

The first build takes a few minutes. Check all four containers are up:

```
docker compose -f docker-compose.prod.yml ps
```


## 8. Load the data

```
docker compose -f docker-compose.prod.yml exec web python manage.py load_stations
docker compose -f docker-compose.prod.yml exec web python manage.py build_network
docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser
```

Run `build_network` a few more times through the day. Different trains run at different times, so each run can add links that were missing. It's done when it reports 0 new links.


## 9. Check it

Open `https://YOUR_ADDRESS` on the laptop and on a phone. The phone should offer to install the app.

- API docs: `https://YOUR_ADDRESS/api/docs/`
- Admin: `https://YOUR_ADDRESS/admin/`


## Useful commands

All of these are run in the `irish-rail-finder` folder on the VM.

| What | Command |
| --- | --- |
| See Django's logs | `docker compose -f docker-compose.prod.yml logs web --tail 50` |
| See the collector's logs | `docker compose -f docker-compose.prod.yml logs collector --tail 20` |
| Restart everything | `docker compose -f docker-compose.prod.yml restart` |
| Put out a new version | `git pull`, then `docker compose -f docker-compose.prod.yml up -d --build` |
| Stop everything | `docker compose -f docker-compose.prod.yml down` (the data is kept) |


## If something goes wrong

- **The site won't load at all:** check that ports 80 and 443 are open under the VM's **Networking** page.
- **Browser warns about the certificate:** look at `docker compose -f docker-compose.prod.yml logs caddy`. It's usually a wrong `SITE_ADDRESS` or a closed port 80.
- **"Bad Request (400)":** `DJANGO_ALLOWED_HOSTS` doesn't match the address in the browser.
- **The admin login says "CSRF verification failed":** `DJANGO_CSRF_TRUSTED_ORIGINS` is missing or doesn't start with `https://`.
- **No trains on the map:** the VM can't reach Irish Rail, or `load_stations` hasn't been run yet.


## Cost

A B2ls_v2 VM costs a small amount per hour from the Azure student credit. Stop it from the portal once the module is graded. A stopped VM keeps its disk and data.
